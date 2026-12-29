/**
 * Agenda — today's plan on a trip: the park and its hours, what is next, and
 * the day's timeline (ported from web/travel/welcome.html, April 2026).
 * Feed: itinerary (server/providers/itinerary.py), a file someone keeps by
 * hand or a generator writes, so the pane always says how old the plans are.
 * The last line also says when the AI at home is offline (feed: llm-status):
 * the travel dashboard has no network pane, where the Airstream shows that.
 */

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { useFeed } from "../lib/useFeed";

export interface AgendaItem {
  name: string;
  type?: string;
  category?: string;
  description?: string;
  confirmed?: boolean;
  warning?: boolean | string;
  park?: string;
  place?: string;
  pass?: string;
  party?: number;
  time: string | null; // "HH:MM", 24-hour; null = no time given
  end: string | null;
}

export interface ItineraryData {
  date: string; // YYYY-MM-DD
  trip_name?: string;
  as_of?: string | null;
  status?: "ok" | "signin_needed" | "blocked" | "error" | null;
  unreadable?: boolean;
  day: {
    label?: string;
    parks: string[];
    park_hours?: string;
    park_reservation: boolean | null;
    items: AgendaItem[];
  } | null;
}

/** Past this age the plans may have changed; Lightning Lanes change most. */
export const STALE_MS = 18 * 60 * 60 * 1000;
/** How long an item without an end time counts as going on. */
const DEFAULT_LENGTH_MIN = 60;

const PARKS: Record<string, { icon: string; accent: string }> = {
  "Magic Kingdom": { icon: "🏰", accent: "#60a5fa" },
  "Hollywood Studios": { icon: "🎬", accent: "#f87171" },
  EPCOT: { icon: "🌐", accent: "#a78bfa" },
  "Animal Kingdom": { icon: "🦁", accent: "#4ade80" },
};

const TYPE_ICONS: Record<string, string> = {
  lightning_lane: "⚡",
  dining: "🍽️",
  hotel: "🏨",
  show: "🎭",
  ride: "🎢",
  activity: "⭐",
  event: "🎉",
  travel: "🚗",
  lounge: "🍸",
  flight: "✈️",
};

const STATUS_TEXT: Record<string, string> = {
  signin_needed: "Plans are not updating: sign-in needed",
  blocked: "Plans are not updating: the last check was blocked",
  error: "Plans are not updating: the last check failed",
};

function minutesOf(time: string | null): number | null {
  if (!time) return null;
  const [h, m] = time.split(":").map(Number);
  return h * 60 + m;
}

/** Start and end in minutes since midnight; an end after midnight counts on. */
export function span(item: AgendaItem): [number, number] | null {
  const start = minutesOf(item.time);
  if (start == null) return null;
  const end = minutesOf(item.end);
  if (end == null) return [start, start + DEFAULT_LENGTH_MIN];
  return [start, end < start ? end + 24 * 60 : end];
}

export function clock(time: string): string {
  const [h, m] = time.split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h >= 12 ? "PM" : "AM"}`;
}

export function countdown(minutes: number): string {
  const h = Math.floor(minutes / 60);
  return h > 0 ? `in ${h}h ${minutes % 60}m` : `in ${minutes}m`;
}

function dateText(date: string): string {
  const d = new Date(`${date}T00:00:00`);
  return isNaN(d.getTime())
    ? date
    : d.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
}

export function details(item: AgendaItem, parks: string[]): string {
  const pass = { single: "Single Pass", multi: "Multi Pass" }[item.pass ?? ""];
  const parts = [
    item.type === "lightning_lane" ? ["Lightning Lane", pass].filter(Boolean).join(" ") : "",
    item.place,
    // The park is news only when it is not the day's one park
    item.park && !(parks.length === 1 && parks[0] === item.park) ? item.park : "",
    item.party ? `for ${item.party}` : "",
    item.description,
  ];
  return parts.filter(Boolean).join(" · ");
}

/** How many fixed-height rows fit in the list's box. */
function useRowCapacity(count: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [capacity, setCapacity] = useState(count);
  useLayoutEffect(() => {
    const list = ref.current;
    if (!list) return;
    const measure = () => {
      const row = list.firstElementChild?.getBoundingClientRect().height;
      if (row) setCapacity(Math.max(1, Math.floor((list.clientHeight + 1) / row)));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(list);
    return () => observer.disconnect();
  }, [count]);
  return { ref, capacity };
}

export function AgendaPane() {
  const data = useFeed<ItineraryData>("itinerary");
  const ai = useFeed<{ state?: string }>("llm-status")?.state;
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);

  const day = data?.day ?? null;
  const asOf = data?.as_of ? new Date(data.as_of) : null;
  const checked = asOf && !isNaN(asOf.getTime()) ? asOf : null;
  const stale = checked != null && now.getTime() - checked.getTime() > STALE_MS;

  const planned = day?.items ?? [];
  const items = stale ? planned.filter((i) => i.type !== "lightning_lane") : planned;
  const hidden = planned.length - items.length;

  const minute = now.getHours() * 60 + now.getMinutes();
  const isPast = (item: AgendaItem) => {
    const s = span(item);
    return s != null && minute >= s[1];
  };
  const next = items.find((i) => span(i) != null && !isPast(i));
  const nextSpan = next ? span(next) : null;

  // Too many for the box: drop what is over first, then the end of the list
  const { ref, capacity } = useRowCapacity(items.length);
  const over = Math.max(0, items.length - capacity);
  const earlier = Math.min(over, items.filter(isPast).length);
  let toDrop = earlier;
  const left = items.filter((i) => !(toDrop > 0 && isPast(i) && toDrop--));
  const rows = left.slice(0, Math.max(1, capacity));
  const later = left.length - rows.length;

  const parks = day?.parks ?? [];
  const accent = PARKS[parks[0]]?.accent ?? "#7f9cf5";

  const notes = [
    data?.unreadable ? "The plan file cannot be read; showing the last good one" : "",
    STATUS_TEXT[data?.status ?? ""] ?? "",
    stale ? "Plans may be out of date" : "",
    hidden > 0
      ? `${hidden} Lightning Lane ${hidden === 1 ? "time" : "times"} not shown`
      : "",
  ].filter(Boolean);

  return (
    <div className="pane agenda-pane" style={{ "--accent-park": accent } as CSSProperties}>
      <div className="ag-head">
        <div className="ag-date">{data ? dateText(data.date) : "Today"}</div>
        <div className="ag-parks">
          {parks.length > 0
            ? parks.map((p) => (
                <span key={p} className="ag-park">
                  {PARKS[p]?.icon ?? "📍"} {p}
                </span>
              ))
            : day && <span className="ag-park">{day.label || "No park planned"}</span>}
        </div>
        {day && parks.length > 0 && (
          <div className="ag-hours">
            {day.park_hours && <span>🕘 {day.park_hours}</span>}
            {day.park_reservation === true && <span className="ag-ok">✓ Reserved</span>}
            {day.park_reservation === false && (
              <span className="ag-warn">⚠ No reservation</span>
            )}
          </div>
        )}
      </div>

      {next && nextSpan && (
        <div className="ag-next">
          <span className="ag-next-icon">{TYPE_ICONS[next.type ?? ""] ?? "✨"}</span>
          <div className="ag-next-text">
            <div className="ag-next-label">Next up</div>
            <div className="ag-next-name">{next.name}</div>
            <div className="ag-next-time">
              {clock(next.time!)}
              {next.end && ` – ${clock(next.end)}`}
            </div>
          </div>
          <div className="ag-next-count">
            {minute < nextSpan[0] ? countdown(nextSpan[0] - minute) : "Now"}
          </div>
        </div>
      )}

      {items.length > 0 ? (
        <div className="ag-list" ref={ref}>
          {rows.map((item, i) => {
            const s = span(item);
            const state =
              s == null ? "" : isPast(item) ? "past" : minute >= s[0] ? "now" : "";
            const detail = details(item, parks);
            return (
              <div key={`${item.time}-${item.name}-${i}`} className={`ag-row ${state}`}>
                <div className="ag-time">
                  {item.time ? clock(item.time) : "No time set"}
                </div>
                <div className="ag-icon">{TYPE_ICONS[item.type ?? ""] ?? "✨"}</div>
                <div className="ag-what">
                  <div className="ag-name">{item.name}</div>
                  {detail && <div className="ag-detail">{detail}</div>}
                </div>
                {item.warning ? (
                  <div className="ag-warn">
                    ⚠ {typeof item.warning === "string" ? item.warning : "Needs booking"}
                  </div>
                ) : (
                  item.confirmed && <div className="ag-ok">✓</div>
                )}
                {item === next && s && (
                  <div className="ag-row-count">
                    {minute < s[0] ? countdown(s[0] - minute) : "Now"}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="ag-empty">
          {!data
            ? "Waiting for the plans…"
            : day
              ? hidden > 0
                ? "Nothing else planned today"
                : "Nothing booked today"
              : "No plans for today"}
        </div>
      )}

      <div className="ag-foot">
        {notes.length > 0 && <div className="ag-warn">⚠ {notes.join(" · ")}</div>}
        <div className="ag-asof">
          {[
            earlier > 0 && `${earlier} earlier`,
            later > 0 && `${later} more later`,
            checked &&
              `Plans as of ${checked.toLocaleString([], {
                weekday: "short",
                month: "short",
                day: "numeric",
                hour: "numeric",
                minute: "2-digit",
              })}`,
            ai && ai !== "ok" && "AI offline: no new place descriptions",
          ]
            .filter(Boolean)
            .join(" · ")}
        </div>
      </div>

      <style>{`
        .agenda-pane {
          --u: min(1vh, 1vw);
          display: flex; flex-direction: column;
          gap: calc(var(--u) * 1.6);
          padding: calc(var(--u) * 2.4);
          background:
            linear-gradient(160deg,
              color-mix(in srgb, var(--accent-park) 22%, transparent) 0%,
              transparent 45%),
            var(--panel-bg);
        }
        .ag-date {
          font-size: calc(var(--u) * 2.2); color: var(--text-secondary);
        }
        .ag-parks {
          display: flex; flex-wrap: wrap; gap: 0 calc(var(--u) * 3);
          font-size: calc(var(--u) * 5); font-weight: 700; line-height: 1.2;
        }
        .ag-hours {
          display: flex; flex-wrap: wrap; gap: 0 calc(var(--u) * 2.4);
          margin-top: calc(var(--u) * 0.4);
          font-size: calc(var(--u) * 2.3);
        }
        .ag-ok { color: #4ade80; }
        .ag-warn { color: #fbbf24; }
        .ag-next {
          display: flex; align-items: center; gap: calc(var(--u) * 2);
          padding: calc(var(--u) * 1.8) calc(var(--u) * 2.2);
          border-radius: var(--radius);
          border: 1px solid color-mix(in srgb, var(--accent-park) 55%, transparent);
          background: color-mix(in srgb, var(--accent-park) 16%, transparent);
        }
        .ag-next-icon { font-size: calc(var(--u) * 5); }
        .ag-next-text { flex: 1; min-width: 0; }
        .ag-next-label {
          font-size: calc(var(--u) * 1.7); letter-spacing: 0.12em;
          text-transform: uppercase; color: var(--accent-park);
        }
        .ag-next-name {
          font-size: calc(var(--u) * 3.4); font-weight: 600; line-height: 1.2;
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
          overflow: hidden;
        }
        .ag-next-time { font-size: calc(var(--u) * 2.2); color: var(--text-secondary); }
        .ag-next-count {
          font-size: calc(var(--u) * 3.6); font-weight: 700; white-space: nowrap;
        }
        .ag-list { flex: 1; min-height: 0; overflow: hidden; }
        .ag-row {
          display: flex; align-items: center; gap: calc(var(--u) * 1.6);
          height: calc(var(--u) * 7.2);
          padding: 0 calc(var(--u) * 1.2);
          border-bottom: 1px solid var(--panel-border);
          border-left: calc(var(--u) * 0.5) solid transparent;
        }
        .ag-row.past { opacity: 0.4; }
        .ag-row.now {
          border-left-color: var(--accent-park);
          background: color-mix(in srgb, var(--accent-park) 12%, transparent);
        }
        .ag-time {
          width: calc(var(--u) * 11.5); flex: none;
          font-size: calc(var(--u) * 2.2); font-variant-numeric: tabular-nums;
        }
        .ag-icon { font-size: calc(var(--u) * 2.8); }
        .ag-what { flex: 1; min-width: 0; }
        .ag-name { font-size: calc(var(--u) * 2.6); font-weight: 500; }
        .ag-detail { font-size: calc(var(--u) * 1.8); color: var(--text-secondary); }
        .ag-name, .ag-detail {
          white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }
        .ag-row > .ag-ok, .ag-row > .ag-warn {
          font-size: calc(var(--u) * 2); white-space: nowrap;
        }
        .ag-empty {
          flex: 1; display: flex; align-items: center; justify-content: center;
          font-size: calc(var(--u) * 3); color: var(--text-secondary);
        }
        .ag-foot { font-size: calc(var(--u) * 1.9); line-height: 1.4; }
        .ag-asof { color: var(--text-secondary); }
        .ag-row-count { display: none; }
        /* Short box: the "next up" card would leave room for two rows. Its
           countdown moves into the row, and the date beside the park. */
        @container (max-height: 600px) {
          .agenda-pane { gap: calc(var(--u) * 0.9); padding: calc(var(--u) * 1.8); }
          .ag-next { display: none; }
          .ag-head {
            display: grid; grid-template-columns: 1fr auto;
            align-items: baseline; column-gap: calc(var(--u) * 2);
          }
          .ag-date { grid-area: 1 / 2; }
          .ag-parks { grid-area: 1 / 1; font-size: calc(var(--u) * 4); }
          .ag-hours { grid-column: 1 / -1; margin-top: 0; font-size: calc(var(--u) * 2); }
          .ag-row { height: calc(var(--u) * 5.8); }
          .ag-row-count {
            display: block; order: 1; white-space: nowrap; font-weight: 700;
            font-size: calc(var(--u) * 2.4); color: var(--accent-park);
          }
        }
      `}</style>
    </div>
  );
}
