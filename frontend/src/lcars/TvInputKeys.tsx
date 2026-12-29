/**
 * The input of the TV on the second display, in a bar of the main screen:
 * a reading of what the TV is on, and a key for each input it can be sent
 * to. Nothing is drawn unless the server says a TV is connected (feed
 * "tv-input", server/providers/hardware/cec.py).
 *
 * Two keys, not one that changes over: what the TV shows is only known
 * from what is said on the HDMI-CEC bus, which may be nothing or out of
 * date, so either input can be asked for at any time.
 */

import { useEffect, useRef, useState } from "react";
import { feedStore, type FeedEnvelope } from "../lib/feedStore";
import { useFeed } from "../lib/useFeed";
import { Caption } from "lcars-ai-composer";
import "./tv-input.css";

interface TvInputState {
  connected: boolean;
  /** "elsewhere": an input that is neither. Null: not known. */
  current?: "dashboard" | "previous" | "elsewhere" | null;
  /** Said on the bus; otherwise only asked for. */
  confirmed?: boolean;
  previous_name?: string;
}

type Target = "dashboard" | "previous";

/** A key stays lit at least this long, and says it failed for this long. */
const LIT_MS = 600;
const FAILED_MS = 5000;

const wait = (ms: number) => new Promise((done) => window.setTimeout(done, ms));

/** Have the server switch the TV, and take in the state that follows. */
async function switchTv(to: Target): Promise<boolean> {
  try {
    const answer = await fetch(`/api/tv-input?to=${to}`, {
      method: "POST",
      headers: { "X-Dashboard-Action": "tv-input" },
    });
    const feed = await fetch("/api/feed/tv-input");
    if (feed.ok) feedStore.set((await feed.json()) as FeedEnvelope);
    return answer.ok;
  } catch {
    return false;
  }
}

function reading(tv: TvInputState, other: string): string {
  if (tv.current === "dashboard") return "TV on Dashboard";
  if (tv.current === "previous") return tv.confirmed ? `TV on ${other}` : `TV sent to ${other}`;
  return tv.current === "elsewhere" ? "TV on another input" : "TV input unknown";
}

export function TvInputKeys() {
  const tv = useFeed<TvInputState>("tv-input");
  const [busy, setBusy] = useState<Target | null>(null);
  const [failed, setFailed] = useState<Target | null>(null);
  // A second tap can come before the first is drawn, so not from the state
  const inFlight = useRef(false);
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  if (!tv?.connected) return null;

  const other = tv.previous_name || "Previous";
  const press = async (to: Target) => {
    if (inFlight.current) return;
    inFlight.current = true;
    window.clearTimeout(timer.current);
    setFailed(null);
    setBusy(to);
    const [ok] = await Promise.all([switchTv(to), wait(LIT_MS)]);
    inFlight.current = false;
    setBusy(null);
    if (ok) return;
    setFailed(to);
    timer.current = window.setTimeout(() => setFailed(null), FAILED_MS);
  };
  const key = (to: Target, name: string) => (
    <button
      type="button"
      className={`lc-seg lc-key s-talk ${busy === to ? "t-active" : "t-normal"}`}
      aria-label={`TV to ${name}`}
      onClick={() => press(to)}
    >
      <Caption>{busy === to ? "Switching" : failed === to ? "No answer" : `To ${name}`}</Caption>
    </button>
  );
  return (
    <>
      <span className="lc-seg reading lc-tv-input">
        <Caption>{reading(tv, other)}</Caption>
      </span>
      {key("dashboard", "Dashboard")}
      {key("previous", other)}
    </>
  );
}
