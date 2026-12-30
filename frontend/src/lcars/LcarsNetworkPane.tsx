/**
 * The router's links, LCARS variant of network-status (rules:
 * the kit's rules/frames.md). Same feed, and the same rules for which link is
 * in use, held ready or not up (panes/NetworkStatusPane.tsx).
 *
 * A list of things watched: the way home first, then the links to the
 * internet, those in use before those held ready before those not up. A
 * link's lamp is filled while it is in use. What is not up is dark and not a
 * warning: at any camp some links have no cable or no signal, and a list
 * that always warned would never be read. The way home does warn.
 */

import type { ReactNode } from "react";
import { ArmFill, Caption, Frame, frameRows, Seg, WatchList, type WatchGroup, type WatchItem } from "lcars-ai-composer";
import { linksOf, shortenName, signalLevel, type PeplinkData, type WanLink } from "../panes/NetworkStatusPane";
import { useFeed, useOldData } from "../lib/useFeed";
import { Lamp, Stale } from "./kit";

/** The plain pane's short name for a link, but a Wi-Fi link's says that it is
 *  one: "Wi-Fi 5 GHz", where that pane's "5 G" could be a phone's. */
const linkName = (name: string) => (/wi-fi wan on /i.test(name) ? name.replace(/^exterior - /i, "").replace(/wan on /i, "") : shortenName(name));

/** A link's line: what the router says of it, and its signal in fifths. */
function linkItem(link: WanLink, kind: "active" | "standby" | "down", i: number): WatchItem {
  const level = kind === "down" ? null : signalLevel(link);
  const says = link.message || (kind === "active" ? "Connected" : kind === "standby" ? "Standby" : "Down");
  return {
    id: `${kind} ${link.name ?? i}`,
    name: linkName(link.name ?? "Link"),
    status: level == null ? says : `${says} · signal ${level}/5`,
    on: kind === "active",
    state: kind === "down" ? "idle" : "normal",
  };
}

const inWords = (state: string) => state.charAt(0) + state.slice(1).toLowerCase().replace(/_/g, " ");

export function LcarsNetworkPane({
  arm = "left",
  shade = "b",
  rows: n,
  columns = 1,
  feed = "peplink",
  model = "llm-status",
}: {
  arm?: "left" | "right";
  shade?: "a" | "b" | "c";
  /** Rows of the list. A link that has no row is counted in the last one. */
  rows: number;
  /** How many columns it may take, in a wide frame, before that. */
  columns?: number;
  /** Where the links are read from, and how the house's own model is. */
  feed?: string;
  model?: string;
}) {
  const router = useFeed<PeplinkData>(feed);
  const gone = !!useOldData(feed)?.gone;
  // The house's own model answers over the same way home
  const llm = useFeed<{ state?: string }>(model);
  const rows = frameRows([n]);

  const { active, standby, down } = linksOf(router?.wan ?? {});
  const home = router?.speedfusion?.status;
  const joined = home === "CONNECTED";
  const groups: WatchGroup[] = [
    {
      items: [
        ...(home && home !== "UNKNOWN"
          ? [{ id: "home", name: "SpeedFusion VPN", status: inWords(home), on: joined, state: joined ? ("normal" as const) : ("warning" as const) }]
          : []),
        ...(llm?.state && llm.state !== "ok"
          ? [{ id: "ai", name: "AI", status: llm.state === "unreachable" ? "Unreachable" : "Model offline", state: "concern" as const }]
          : []),
      ],
    },
    {
      items: [
        ...active.map((link, i) => linkItem(link, "active", i)),
        ...standby.map((link, i) => linkItem(link, "standby", i)),
        ...down.map((link, i) => linkItem(link, "down", i)),
      ],
    },
  ];
  const drawn = gone ? groups.map((g) => ({ ...g, items: g.items.map((item) => ({ ...item, on: false, state: "idle" as const })) })) : groups;
  const words: ReactNode = router?.clients != null && (
    <Caption>
      {router.clients} device{router.clients === 1 ? "" : "s"}
    </Caption>
  );

  return (
    <Frame
      arm={arm}
      shade={shade}
      // The ways out of the trailer
      about="link"
      rows={rows}
      top={
        <>
          {arm === "right" && <Lamp feed={feed} signal="link" />}
          <Seg grow>
            <Caption>Network</Caption>
          </Seg>
          {arm === "left" && <Lamp feed={feed} signal="link" />}
        </>
      }
      bottom={
        <Seg grow>
          {words}
          <Stale feed={feed} />
        </Seg>
      }
    >
      <ArmFill from={2} to={rows.tail + 1} />
      <WatchList row={rows.span(0, n - 1)} rows={n} data={{ groups: drawn, columns, empty: router ? "No links" : "Awaiting router" }} />
    </Frame>
  );
}
