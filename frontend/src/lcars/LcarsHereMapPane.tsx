/**
 * The map of where the trailer is, LCARS variant of the map pane (rules:
 * the kit's rules/frames.md). Like the photo board's map (LcarsBoardMapPane) it
 * fills its frame and lies under the bars and the arm, and its credit is in
 * the bottom bar.
 *
 * Under way (`follow`) it keeps the trailer in the middle of what is seen.
 * Parked it shows the area of the places nearby and stays put, so that a
 * place's mark says where it is from here and no new map is fetched every
 * twenty seconds over a camp's connection. The mark is that of the place in
 * the picture (lib/useSpotlight.ts), with its number in the list, its name
 * and how far it is.
 */

import { useMemo, useState, type ReactNode } from "react";
import { Marker } from "react-leaflet";
import { ArmFill, Caption, Frame, frameRows, Seg } from "lcars-ai-composer";
import type { MapKind } from "../lib/mapTiles";
import { useFeed } from "../lib/useFeed";
import { useSpotlight, type SpotlightActivity } from "../lib/useSpotlight";
import { FitSeen, homeIcon, Marks } from "./LcarsBoardMapPane";
import { FitCaption, Lamp } from "./kit";
import { LiveMap, MapCreditLine } from "./LiveMap";

type Place = [lat: number, lon: number];

/** How wide a map tile is drawn, in px of the display. */
const TILE_SHOWN_PX = 256;
/** Under way about 70 miles are seen from side to side of a wide frame: half an
 *  hour ahead, and enough towns that one is named. */
const FOLLOW_ZOOM = 10;

/** The corners of an area that holds nearly all of a list of places. A family
 *  photo from far away would otherwise shrink the camp to a dot. */
function areaOf(places: SpotlightActivity[]): Place[] {
  if (places.length === 0) return [];
  const ends = (values: number[]) => {
    const sorted = [...values].sort((a, b) => a - b);
    const at = (share: number) => sorted[Math.round(share * (sorted.length - 1))];
    return [at(0.05), at(0.95)];
  };
  const [south, north] = ends(places.map((p) => p.lat!));
  const [west, east] = ends(places.map((p) => p.lon!));
  return [
    [south, west],
    [north, east],
  ];
}

export function LcarsHereMapPane({
  arm = "left",
  shade = "c",
  scale = 1,
  follow = false,
  railLead,
  railEnd,
  feed = "gps",
  places = "activities",
}: {
  arm?: "left" | "right";
  shade?: "a" | "b" | "c";
  /** The scale the screen is drawn at (LcarsScreen): a tile is that much
   *  smaller on the display than the map is told. */
  scale?: number;
  /** Under way: the trailer stays in the middle. */
  follow?: boolean;
  railLead?: ReactNode;
  railEnd?: ReactNode;
  /** Where the position is read from, and the places nearby. */
  feed?: string;
  places?: string;
}) {
  const at = useFeed<{ latitude?: number; longitude?: number }>(feed);
  const { activities, index, activity, locationName } = useSpotlight(undefined, places);
  const [lat, lon] = [at?.latitude, at?.longitude];
  const home = useMemo<Place | null>(() => (lat != null && lon != null ? [lat, lon] : null), [lat, lon]);
  const place = follow ? null : activity;
  const area = useMemo(() => areaOf(activities), [activities]);
  // The place's own mark is always in sight, wherever it is
  const seen = follow || area.length === 0 ? [] : [...area, ...(place ? [[place.lat!, place.lon!] as Place] : [])];
  const positions = home ? [...seen, home] : seen;
  const shown = useMemo(() => {
    const list: SpotlightActivity[] = [];
    if (place) list[index] = place;
    return list;
  }, [place, index]);

  // A screen drawn smaller asks for a larger map, to show the same stretch
  const nearest = (zoom: number) => zoom - Math.log2(scale);
  const rows = frameRows([1]);
  const [credit, setCredit] = useState<MapKind>("dark");
  return (
    <Frame
      arm={arm}
      shade={shade}
      // A map, and places on it, fetched over the network
      about="link"
      rows={rows}
      top={
        <>
          {railLead}
          {arm === "right" && <Lamp feed={feed} signal="link" />}
          {/* Under way the area's name is that of the last stop (LcarsMotionPane) */}
          <Seg grow>
            <FitCaption>{(!follow && locationName) || "Map"}</FitCaption>
          </Seg>
          {arm === "left" && <Lamp feed={feed} signal="link" />}
          {railEnd}
        </>
      }
      bottom={
        <Seg grow>
          {positions.length > 0 && <MapCreditLine of={credit} />}
          {place && (
            <Caption>
              Place {index + 1} of {activities.length}
            </Caption>
          )}
        </Seg>
      }
    >
      <ArmFill from={2} to={rows.tail + 1} />
      {/* Under the whole frame: the bars, the arm and the corners are drawn over it */}
      <div className="lc-b lc-map lc-map-under" style={{ gridRow: `1 / ${rows.tail + 2}` }}>
        {positions.length > 0 && (
          <LiveMap center={home ?? positions[0]} zoom={nearest(follow ? FOLLOW_ZOOM : 12)} size={2 ** Math.round(Math.log2(TILE_SHOWN_PX / scale))} onCredit={setCredit}>
            <FitSeen positions={positions} maxZoom={nearest(follow ? FOLLOW_ZOOM : 14)} />
            {home && <Marker position={home} icon={homeIcon()} interactive={false} zIndexOffset={5000} />}
            {place && <Marks shown={shown} home={home} first={index} />}
          </LiveMap>
        )}
      </div>
    </Frame>
  );
}
