/**
 * The mark on a pane whose readings are not from now, and since when
 * (lib/feedAge.ts). PaneHost lays it over every pane, from the feeds the
 * pane's catalogue entry names, so a pane needs nothing of its own. A look
 * that draws the whole screen has its own mark.
 */

import { MAY_BE, staleWords } from "../lib/feedAge";
import { useOldData } from "../lib/useFeed";
import { catalogEntry } from "../layout/constraints";

/** What a feed's readings are, for a pane that has more than one feed. */
const READING: Record<string, string> = {
  gps: "Position",
  motion: "Speed",
  peplink: "Network",
  victron: "Power",
  weather: "Weather",
  canvas: "School work",
  "school-calendar": "School calendar",
};

/** The feeds of a pane that can be too old. The speed is as old as the position
 *  it follows from: one of them says it. */
export function agingFeeds(feeds: string[]): string[] {
  return feeds.filter((feed) => feed in MAY_BE && !(feed === "motion" && feeds.includes("gps")));
}

function OldReading({ feed, named }: { feed: string; named: boolean }) {
  const old = useOldData(feed);
  if (!old) return null;
  const words = staleWords(old, new Date());
  return <div className="pane-old">{named ? `${READING[feed]} ${words.charAt(0).toLowerCase()}${words.slice(1)}` : words}</div>;
}

export function OldReadings({ pane }: { pane: string }) {
  const feeds = catalogEntry(pane)?.feeds ?? [];
  const aging = agingFeeds(feeds);
  if (aging.length === 0) return null;
  return (
    <div className="pane-old-marks">
      {aging.map((feed) => (
        <OldReading key={feed} feed={feed} named={feeds.length > 1} />
      ))}
    </div>
  );
}
