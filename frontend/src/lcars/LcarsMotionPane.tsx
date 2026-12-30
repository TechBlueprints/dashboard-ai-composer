/**
 * Under way, LCARS variant of motion-speed (rules: the kit's rules/frames.md).
 * The speed as the screen's one large figure, how far the last stop is
 * behind, and the position.
 *
 * The place's name is that of the last stop: the search for it waits until
 * the trailer stands still (spool/feeds.py), so it is never said to be where
 * the trailer is now.
 *
 * A speed is of now or it is nothing. Once the position is old it is drawn
 * dark at once, not after a day as other readings are, and the bottom bar
 * says since when. That bar also says what the position is from: only the
 * router's own receiver knows a speed.
 */

import type { ReactNode } from "react";
import { ArmBlock, BigFigure, Caption, FitLine, Frame, frameRows, Row, Seg } from "lcars-ai-composer";
import { useFeed, useOldData } from "../lib/useFeed";
import { Lamp, Stale } from "./kit";

interface Position {
  latitude?: number;
  longitude?: number;
  speed_mph?: number | null;
  source?: string;
}
interface Motion {
  speed_mph?: number | null;
}
interface LastStop {
  place?: { name?: string };
  lat?: number;
  lon?: number;
}

/** The feeds it is drawn from. */
export const MOTION_FEEDS = { position: "gps", motion: "motion", stop: "nearby-place" };

/** The lines under the speed. */
const LINES = 2;

/** What a position is from (the server's location providers), in a word or two. */
const FROM: Record<string, string> = {
  "peplink-gps": "Router GPS",
  "cell-tower": "Cell tower",
  manual: "Set by hand",
  "ip-geolocation": "Internet address",
};

const EARTH_MILES = 3958.8;
const rad = (degrees: number) => (degrees * Math.PI) / 180;
/** Miles between two places, as the crow flies. */
function miles(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const a = Math.sin(rad(lat2 - lat1) / 2) ** 2 + Math.cos(rad(lat1)) * Math.cos(rad(lat2)) * Math.sin(rad(lon2 - lon1) / 2) ** 2;
  return 2 * EARTH_MILES * Math.asin(Math.sqrt(a));
}
const far = (mi: number) => `${mi < 10 ? mi.toFixed(1) : Math.round(mi)} mi`;
const degrees = (value: number, [plus, minus]: string) => `${Math.abs(value).toFixed(4)}° ${value < 0 ? minus : plus}`;

export function LcarsMotionPane({
  arm = "left",
  shade = "b",
  rows: n = 6,
  railLead,
  railEnd,
  feeds = MOTION_FEEDS,
}: {
  arm?: "left" | "right";
  shade?: "a" | "b" | "c";
  /** The frame's rows: the last two are lines, the others the speed's. */
  rows?: number;
  railLead?: ReactNode;
  railEnd?: ReactNode;
  /** Where they are read from: the position, the motion, the last stop. */
  feeds?: typeof MOTION_FEEDS;
}) {
  const at = useFeed<Position>(feeds.position);
  const motion = useFeed<Motion>(feeds.motion);
  const stop = useFeed<LastStop>(feeds.stop);
  const old = useOldData(feeds.position);
  const tall = n - LINES;
  const rows = frameRows([tall, LINES]);

  const speed = at?.speed_mph ?? motion?.speed_mph;
  const state = old || speed == null ? "idle" : "normal";
  const here = at?.latitude != null && at?.longitude != null ? ([at.latitude, at.longitude] as const) : null;
  const behind = here && stop?.lat != null && stop?.lon != null ? far(miles(...here, stop.lat, stop.lon)) : null;
  const from = stop?.place?.name ? [behind, stop.place.name].filter(Boolean).join(" · ") : null;
  const position = here && `${degrees(here[0], "NS")} · ${degrees(here[1], "EW")}`;

  const lines: Array<[label: string, words: string | null]> = [
    ["Last stop", from],
    ["Position", position],
  ];
  return (
    <Frame
      arm={arm}
      shade={shade}
      // The trailer's own telemetry
      about="talk"
      rows={rows}
      top={
        <>
          {railLead}
          {arm === "right" && <Lamp feed={feeds.position} signal="talk" />}
          <Seg grow>
            <Caption>Motion</Caption>
          </Seg>
          {arm === "left" && <Lamp feed={feeds.position} signal="talk" />}
          {railEnd}
        </>
      }
      bottom={
        <Seg grow>
          <Stale feed={feeds.position} />
          {at?.source && FROM[at.source] && <Caption>{FROM[at.source]}</Caption>}
        </Seg>
      }
    >
      <ArmBlock row={rows.span(0, tall - 1)} kind="label" tall state={state}>
        Speed
      </ArmBlock>
      <BigFigure row={rows.span(0, tall - 1)} rows={tall} data={{ value: speed == null ? "--" : String(Math.round(speed)), unit: "MPH", state }} />
      {lines.map(([label, words], i) => [
        <ArmBlock key={label} row={rows.at(tall + i)} kind="label" shade={i + 1} state={words && !(old && label === "Position") ? "normal" : "idle"}>
          {label}
        </ArmBlock>,
        <Row key={`${label} is`} row={rows.at(tall + i)}>
          <FitLine key={words} min={0.45} state={words && !(old && label === "Position") ? "normal" : "idle"}>
            {words ?? "Not known"}
          </FitLine>
        </Row>,
      ])}
    </Frame>
  );
}
