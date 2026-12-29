/**
 * The mirror of the second display on the room's Cast TVs, from the main
 * screen: a key in the photo frame's bottom bar, beside the TV input keys,
 * and the list it opens over the lower part of the picture. The list has a
 * row for each TV found (its key on the arm, its name, what it is doing)
 * and one that stops them all. Nothing is drawn unless the server has the
 * feed "tv-cast" (server/providers/hardware/cast.py).
 *
 * A TV's key says what a touch does, START or STOP, and is lit for the touch
 * only. What the TV is doing is the reading beside its name, and the name is
 * lit while the mirror is on it (compare the kit's
 * guide/widgets/switch-rows.md).
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { feedStore, type FeedEnvelope } from "../lib/feedStore";
import { useFeed } from "../lib/useFeed";
import { ArmFill, Caption, StripName, type FrameRows } from "lcars-ai-composer";
import { firstName } from "./LcarsPhotoPane";
import "./tv-cast.css";

interface Tv {
  id: string;
  name: string;
  /** "waiting": it did not work, and is tried again. "ended": the mirror is
   *  gone from the TV and is not tried again; `error` says why. */
  status: "off" | "starting" | "on" | "waiting" | "ended";
  error: string;
}
interface TvCastState {
  tvs: Tv[];
  max: number;
  /** False: there is no second display to take the picture from. */
  picture?: boolean;
}

/** A key stays lit at least this long, and a refusal is shown this long. */
const LIT_MS = 600;
const FAILED_MS = 5000;
/** How often the open list looks, and how long it stays open untouched. */
const LOOK_MS = 1500;
const CLOSE_MS = 60_000;
/** Rows of the frame for the picture and its strip, at least. */
const PICTURE_ROWS = 3;
/** Up to this many TVs have rows two high; more have one each. */
const TALL_TVS = 5;

const wait = (ms: number) => new Promise((done) => window.setTimeout(done, ms));
const asked = (tv: Tv) => tv.status !== "off" && tv.status !== "ended";

/** Take in the feed. False when the server says it has none. */
async function look(): Promise<boolean> {
  try {
    const feed = await fetch("/api/feed/tv-cast");
    if (feed.ok) feedStore.set((await feed.json()) as FeedEnvelope);
    return feed.status !== 404;
  } catch {
    return true; // the next look may get through
  }
}

/** Ask the server. What it said against it, or "" when it was done. */
async function castTo(tv: string, on: boolean, max: number): Promise<string> {
  let refused = "No answer";
  try {
    const answer = await fetch(`/api/tv-cast?tv=${encodeURIComponent(tv)}&on=${on ? 1 : 0}`, {
      method: "POST",
      headers: { "X-Dashboard-Action": "tv-cast" },
    });
    refused = answer.ok ? "" : answer.status === 409 ? `${max} at most` : answer.status === 404 ? "TV gone" : "Not done";
  } catch {
    /* no answer */
  }
  await look();
  return refused;
}

export interface TvCast {
  /** The key for the bottom bar; null where there is no such feed. */
  bar: ReactNode;
  /** The open list: how many of the frame's rows it has, and its cells from
   *  row `first` on. Null while it is closed. */
  list: { rows: number; draw: (rows: FrameRows, first: number) => ReactNode } | null;
}

/** `room`: rows of the frame, the picture's strip included. */
export function useTvCast(room: number): TvCast {
  const cast = useFeed<TvCastState>("tv-cast");
  const [open, setOpen] = useState(false);
  // The page keeps the last of each feed, also of one since turned off
  const [gone, setGone] = useState(false);
  const known = cast !== null;
  useEffect(() => {
    if (known) look().then((there) => setGone(!there));
  }, [known]);
  const [busy, setBusy] = useState<string[]>([]);
  const [failed, setFailed] = useState<{ tv: string; why: string } | null>(null);
  // A second tap on a key can come before the first is drawn, so not from
  // the state. Another TV's key does not wait for this one's.
  const inFlight = useRef(new Set<string>());
  const failTimer = useRef(0);
  const closeTimer = useRef(0);

  const stayOpen = useCallback(() => {
    window.clearTimeout(closeTimer.current);
    closeTimer.current = window.setTimeout(() => setOpen(false), CLOSE_MS);
  }, []);
  useEffect(() => {
    if (!open) return;
    look();
    stayOpen();
    const timer = window.setInterval(look, LOOK_MS);
    return () => {
      window.clearInterval(timer);
      window.clearTimeout(closeTimer.current);
    };
  }, [open, stayOpen]);
  useEffect(() => () => window.clearTimeout(failTimer.current), []);

  if (!cast || gone) return { bar: null, list: null };

  const press = async (tv: string, on: boolean) => {
    if (inFlight.current.has(tv)) return;
    inFlight.current.add(tv);
    stayOpen();
    window.clearTimeout(failTimer.current);
    setFailed(null);
    setBusy([...inFlight.current]);
    const [why] = await Promise.all([castTo(tv, on, cast.max), wait(LIT_MS)]);
    inFlight.current.delete(tv);
    setBusy([...inFlight.current]);
    if (!why) return;
    setFailed({ tv, why });
    failTimer.current = window.setTimeout(() => setFailed(null), FAILED_MS);
  };

  const count = cast.tvs.filter((tv) => tv.status === "on").length;
  const noPicture = cast.picture === false && cast.tvs.some(asked);
  const bar = (
    <button
      type="button"
      className="lc-seg lc-key s-talk t-normal"
      aria-expanded={open}
      aria-label="Cast to TVs"
      onClick={() => setOpen(!open)}
    >
      <Caption>{open ? "Close" : count ? `Cast · ${count}` : "Cast"}</Caption>
    </button>
  );
  if (!open) return { bar, list: null };

  const height = cast.tvs.length <= TALL_TVS ? 2 : 1;
  // Those that do not fit are the last by name; the hotel's list is short
  const tvs = cast.tvs.slice(0, Math.floor((room - PICTURE_ROWS - height) / height));
  const lost = cast.tvs.length - tvs.length;
  const key = (row: string, tv: string, on: boolean, name: string, says: string) => (
    <button
      key={`key-${tv}`}
      type="button"
      className={`lc-a lc-blk lc-key s-talk t-normal ${height > 1 ? "tall" : ""} ${busy.includes(tv) ? "lit" : ""}`}
      style={{ gridRow: row }}
      aria-label={name}
      onClick={() => press(tv, on)}
    >
      {says}
    </button>
  );
  const says = (tv: Tv): [string, string] => {
    if (failed?.tv === tv.id) return [failed.why, "value t-warning"];
    if (tv.status === "off") return ["Off", "value t-idle"];
    if (tv.status === "ended") return [tv.error || "Off", tv.error ? "value t-normal" : "value t-idle"];
    if (tv.status === "waiting") return [tv.error || "No answer", "value t-warning"];
    if (cast.picture === false) return ["No picture", "value t-warning"];
    return [tv.status === "on" ? "On" : "Starting", "value t-normal"];
  };
  const summary =
    failed?.tv === "all"
      ? failed.why
      : noPicture
        ? "No second display to show"
        : !cast.tvs.length
          ? "No TVs found"
          : lost > 0
            ? `${lost} more not listed`
            : count
              ? `Second display on ${count} of ${cast.tvs.length}`
              : "Second display on no TV";

  const draw = (rows: FrameRows, first: number) => {
    const at = (n: number) => rows.span(first + n * height, first + (n + 1) * height - 1);
    return (
      <>
        {tvs.map((tv, n) => {
          const on = asked(tv);
          const [text, tone] = says(tv);
          return [
            key(at(n), tv.id, !on, `${on ? "Stop" : "Start"} ${tv.name}`, on ? "Stop" : "Start"),
            <div key={`tv-${tv.id}`} className="lc-b lc-strip lc-cast" style={{ gridRow: at(n) }}>
              {/* A TV is reached over the network, and lit while it is */}
              <StripName key={tv.name} about="link" lit={tv.status === "on"}>
                {firstName(tv.name)}
              </StripName>
              <span className={`lc-blk lc-cast-says ${tone}`}>{text}</span>
            </div>,
          ];
        })}
        {tvs.length ? (
          key(at(tvs.length), "all", false, "Stop all TVs", "All off")
        ) : (
          <ArmFill from={rows.at(first)} to={rows.tail + 1} />
        )}
        <div className="lc-b lc-row" style={{ gridRow: at(tvs.length) }}>
          <span className={`lc-line ${noPicture ? "t-warning" : "t-normal"}`}>{summary}</span>
        </div>
      </>
    );
  };
  return { bar, list: { rows: (tvs.length + 1) * height, draw } };
}
