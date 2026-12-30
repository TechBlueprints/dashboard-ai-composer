/**
 * The mark on a pane whose readings are not from now, and since when
 * (lib/feedAge.ts). PaneHost lays it over every pane, from the feeds the
 * pane's catalogue entry names, so a pane needs nothing of its own. A look
 * that draws the whole screen has its own mark.
 */

import { staleWords } from "../lib/feedAge";
import { useFeedCard, useOldData } from "../lib/useFeed";
import { catalogEntry } from "../layout/constraints";

/** The feeds of a pane whose age is worth a word. The speed is as old as the
 *  position it follows from: one of them says it. */
export function agingFeeds(feeds: string[]): string[] {
  return feeds.filter((feed) => !(feed === "motion" && feeds.includes("gps")));
}

/** `named`: with what the readings are, on a pane that has more than one feed. */
function OldReading({ feed, named }: { feed: string; named: boolean }) {
  const old = useOldData(feed);
  const card = useFeedCard(feed);
  // A feed whose data does not age has no time on its card
  if (!old || !card?.old_after_minutes) return null;
  const words = staleWords(old, new Date());
  return <div className="pane-old">{named ? `${card.title} ${words.charAt(0).toLowerCase()}${words.slice(1)}` : words}</div>;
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
