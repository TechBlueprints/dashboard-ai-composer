/**
 * The photo board's map, in a frame of its own. The owner, 2026-12-24, of
 * the map that was a card on the board: "Lets move the map to the bottom right
 * corner under the schedule it it's own curved pane".
 *
 * A C frame whose arm is on the screen's outer side, so its curve is the
 * screen's bottom right corner. The top bar names the area; the bottom
 * bar says whose map it is and counts the places found in it. The owner,
 * 2026-12-27: "on the maps portion of lcars, for credit I think we could
 * always show it in the bottom rail rather than on top of the map. I also
 * think the map should fill the area, and be wrapped under the column and
 * bars". So the map is as large as its frame and lies under it: it is
 * seen right up to the bars, the arm and their inner curves, and every
 * mark and name keeps to the part that is seen (seen). The map shows the whole area and
 * stays put; only the marks move, one for each card on the board with that
 * card's number and colour, the featured card's in front, and beside a
 * mark its place's name where the map has room for it. Cards at
 * one spot share one ring, with a line out to each one's number and name.
 * Where each mark stands and how it is drawn is the kit's (its numbered
 * marks: standMarks, drawMark, drawPile); this file gives them the live
 * map as their ground and puts each drawing on it.
 *
 * A television is not touched: the map does not drag or zoom. Where the
 * board is on a display that is touched, a touch on a mark lights the card
 * that shows its place for a moment (the kit's link.ts; cardName here): the
 * owner, 2026-12-26, "ones where we have poi / map items, it would be good
 * if the map items when clicked flashed the picture they were
 * highlighitng", and of leaving that off the travel screens, "why leave it
 * off?". At rest a mark is drawn as it always was.
 */

import L from "leaflet";
import { useEffect, useMemo, useState } from "react";
import { Marker, useMap, useMapEvents } from "react-leaflet";
import type { MapKind } from "../lib/mapTiles";
import { useFeed } from "../lib/useFeed";
import {
  ArmFill,
  Caption,
  drawMark,
  drawPile,
  forgetMarkWidths,
  Frame,
  frameRows,
  light,
  MARK_REACH,
  markInFront,
  markRoom,
  markSpots,
  Seg,
  standMarks,
  useLinks,
  type FrameShade,
  type MarkDrawing,
  type MarkGround,
  type MarkSpot,
  type NumberedMark,
} from "lcars-ai-composer";
import { Lamp } from "./kit";
import { cardName, keyOf, type BoardState, type Item } from "./LcarsBoardPane";
import { firstName, pictureFrom } from "./LcarsPhotoPane";
import { LABEL_W as PLAN_ARM_W } from "./LcarsPlanPane";
import { useDisplayScale } from "./kit";
import { LiveMap, MapCreditLine } from "./LiveMap";

/** Nothing is written on the arm. It stands under the plan's, on the same
 *  side, so it is as wide: the column has one spine with one edge, as the
 *  kiosk's column of two frames has. It was 6vh, as wide as its corner,
 *  until 2026-12-25 (ARM_LEAST, the kit's chrome.tsx). */
const ARM_W = PLAN_ARM_W;

/** The map's tiles are drawn this many screen pixels wide: twice their own
 *  size on a display much taller than the kiosk's (a 4K television), so
 *  the map's labels can be read. */
const TILE_SHOWN_PX = window.innerHeight >= 1600 ? 512 : 256;

interface GpsData {
  latitude?: number;
  longitude?: number;
}


/** A mark drawn as it was the last time is the same icon, so the map
 *  leaves it on the page: a mark that is put on the page anew between a
 *  finger's coming down and its lifting loses the touch. */
const icons = new Map<string, L.DivIcon>();
function iconOf({ html, size }: MarkDrawing): L.DivIcon {
  const key = `${size} ${html}`;
  let icon = icons.get(key);
  if (!icon) {
    if (icons.size > 400) icons.clear();
    icon = L.divIcon({
      className: "lw-pin-at",
      html,
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2],
    });
    icons.set(key, icon);
  }
  return icon;
}


/** Fits the map's seen part to the places: the whole area, with room at
 *  each edge for a mark that stands on it. */
export function FitSeen({ positions, maxZoom }: { positions: [number, number][]; maxZoom: number }) {
  const map = useMap();
  const key = JSON.stringify(positions);
  useEffect(() => {
    // Not animated: this runs again on every feed poll, and an animated fit is cancelled before it lands
    const fit = () => {
      map.invalidateSize();
      const size = map.getSize();
      if (size.x === 0 || size.y === 0) return;
      const vh = window.innerHeight / 100;
      const { room } = markRoom(groundOf(map));
      if (positions.length >= 2) {
        map.fitBounds(L.latLngBounds(positions), {
          maxZoom,
          animate: false,
          paddingTopLeft: [room[0] + 3 * vh, room[1] + 3.5 * vh],
          paddingBottomRight: [size.x - room[2] + 3 * vh, size.y - room[3] + 3 * vh],
        });
      } else if (positions.length === 1) {
        map.setView(positions[0], Math.min(12, maxZoom), { animate: false });
        // The one place stands in the middle of what is seen
        map.panBy([size.x / 2 - (room[0] + room[2]) / 2, size.y / 2 - (room[1] + room[3]) / 2], { animate: false });
      }
    };
    const timer = window.setTimeout(fit, 100);
    const observer = new ResizeObserver(fit);
    observer.observe(map.getContainer());
    return () => {
      window.clearTimeout(timer);
      observer.disconnect();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, key, maxZoom]);
  return null;
}

/** The map as the kit's marks stand on it (numberedMarks.ts): where a place
 *  is in the map's own px, and the element its words are measured in. */
const groundOf = (map: L.Map): MarkGround => ({
  el: map.getContainer(),
  size: map.getSize(),
  point: (at) => map.latLngToContainerPoint(at),
  place: ({ x, y }) => {
    const at = map.containerPointToLatLng(L.point(x, y));
    return [at.lat, at.lng];
  },
});

/** The marks of the cards on the board. A touch on a mark, or on the map
 *  beside one, lights that mark's card. At a spot with several cards a
 *  touch on a card's number or name lights that card, and a touch on the
 *  ring lights them all: the ring is the mark of each. `first`: the place in
 *  the list of the featured one, whose mark has a second ring. */
export function Marks({ shown, home, first = 0 }: { shown: Array<Item | null>; home: [number, number] | null; first?: number }) {
  // The cards whose marks were touched a moment ago
  const { lit } = useLinks();
  const marks = useMemo(
    () =>
      shown.flatMap((item, place): NumberedMark[] =>
        item && typeof item.lat === "number" && typeof item.lon === "number"
          ? [
              {
                place,
                id: cardName(place),
                about: pictureFrom(item),
                at: [item.lat, item.lon],
                // Of several names joined by ";" only the first, as on the card
                name: firstName(item.name ?? ""),
                note: typeof item.distance === "string" ? item.distance : "",
              },
            ]
          : [],
      ),
    [shown],
  );
  // What each card shows, for a mark's own key: a new picture is a new mark
  const keys = shown.map((item) => (item ? keyOf(item) : ""));
  // The map moved, or was given its size: the room is counted again
  const [moved, setMoved] = useState(0);
  const again = () => setMoved((n) => n + 1);
  const map = useMapEvents({
    moveend: again,
    zoomend: again,
    resize: again,
    click(e) {
      const vh = window.innerHeight / 100;
      let least = MARK_REACH * vh;
      let nearest: MarkSpot | null = null;
      for (const spot of markSpots(groundOf(map), marks, home)) {
        const far = Math.hypot(spot.point.x - e.containerPoint.x, spot.point.y - e.containerPoint.y);
        if (far < least) [least, nearest] = [far, spot];
      }
      nearest?.cards.forEach((card) => light(card.id));
    },
  });
  useEffect(() => {
    // The words are measured in the look's own letters: what was measured
    // before those were loaded is measured again
    let live = true;
    const anew = () => {
      if (!live) return;
      forgetMarkWidths();
      again();
    };
    void document.fonts.ready.then(anew);
    document.fonts.addEventListener("loadingdone", anew);
    return () => {
      live = false;
      document.fonts.removeEventListener("loadingdone", anew);
    };
  }, []);
  const { spots, piles, words } = useMemo(
    () => standMarks(groundOf(map), marks, home, lit),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [map, marks, home?.[0], home?.[1], lit, moved],
  );
  return (
    <>
      {spots.map((spot) => {
        const pile = piles.get(spot);
        const { place, about } = spot.cards[0];
        const touched = spot.cards.some((card) => lit.has(card.id));
        return pile ? (
          <Marker
            key={`at-${spot.cards.map((card) => `${card.place}-${keys[card.place]}`).join("+")}`}
            position={spot.at}
            icon={iconOf(drawPile(spot, pile, lit))}
            zIndexOffset={markInFront(place, touched)}
            keyboard={false}
            eventHandlers={{
              click(e) {
                const line = (e.originalEvent.target as HTMLElement | null)?.closest?.<HTMLElement>("[data-place]");
                if (line) light(cardName(Number(line.dataset.place)));
                else spot.cards.forEach((card) => light(card.id));
              },
            }}
          />
        ) : (
          <Marker
            key={`${place}-${keys[place]}`}
            position={spot.at}
            icon={iconOf(drawMark(place + 1, about, place === first, touched, words.get(place) ?? null))}
            zIndexOffset={markInFront(place, touched)}
            keyboard={false}
            eventHandlers={{ click: () => light(cardName(place)) }}
          />
        );
      })}
    </>
  );
}

/** Where the family is. */
export function homeIcon(): L.DivIcon {
  const size = 2.2 * (window.innerHeight / 100);
  return L.divIcon({
    className: "lw-pin-at",
    html: `<div class="lw-pin-home"></div>`,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });
}

/** The middle of a list of numbers, less its outliers: from the 2nd to the
 *  98th in a hundred. */
function spread(values: number[]): [number, number] {
  const sorted = [...values].sort((a, b) => a - b);
  const at = (share: number) => sorted[Math.min(sorted.length - 1, Math.max(0, Math.round(share * (sorted.length - 1))))];
  return [at(0.02), at(0.98)];
}

export function LcarsBoardMapPane({
  board,
  arm = "right",
  shade = "c",
  home: at = "gps",
}: {
  board: BoardState;
  /** The arm is on the screen's outer side, the right. On the left it
   *  stands between the photos and the map (LcarsScreen, LCARS_FRAMES). */
  arm?: "left" | "right";
  shade?: FrameShade;
  /** The feed that says where the family is. */
  home?: string;
}) {
  const { photos, places, shown, place } = board;
  const gps = useFeed<GpsData>(at);

  // The whole area, whatever is on the board just now
  const home: [number, number] | null = gps?.latitude != null && gps?.longitude != null ? [gps.latitude, gps.longitude] : null;
  const bounds = useMemo(() => {
    const located = [...photos, ...places].filter((i) => typeof i.lat === "number" && typeof i.lon === "number");
    if (located.length === 0) return home ? [home] : [];
    const [south, north] = spread(located.map((i) => i.lat!));
    const [west, east] = spread(located.map((i) => i.lon!));
    return [[south, west], [north, east], ...(home ? [home] : [])] as [number, number][];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [photos, places, home?.[0], home?.[1]]);
  const centre = home ?? bounds[0] ?? null;

  // The screen is drawn at a scale (LcarsScreen): a tile is that much
  // smaller on the display than the map is told
  const scale = useDisplayScale();
  const tileSize = 2 ** Math.round(Math.log2(TILE_SHOWN_PX / scale));

  const rows = frameRows([1]);
  // Whose map is seen: the frame's bottom bar says it
  const [credit, setCredit] = useState<MapKind>("dark");
  return (
    <Frame
      arm={arm}
      shade={shade}
      // Places, and a map of them, fetched over the network
      about="link"
      rows={rows}
      armWidth={ARM_W}
      top={
        // The lamp is at the bar's open end
        arm === "left" ? (
          <>
            <Seg grow>
              <Caption>{place ?? "Awaiting places"}</Caption>
            </Seg>
            <Seg width="2.2vh" />
            <Lamp feed={board.feeds.places} signal="link" />
          </>
        ) : (
          <>
            <Lamp feed={board.feeds.places} signal="link" />
            <Seg width="2.2vh" />
            <Seg grow>
              <Caption>{place ?? "Awaiting places"}</Caption>
            </Seg>
          </>
        )
      }
      bottom={
        <Seg grow>
          {centre && <MapCreditLine of={credit} />}
          {places.length > 0 && <Caption>{places.length} places</Caption>}
        </Seg>
      }
    >
      <ArmFill from={2} to={rows.tail + 1} />
      {/* Under the whole frame: the bars, the arm and the corners are drawn over it */}
      <div className="lc-b lc-map lc-map-under" style={{ gridRow: `1 / ${rows.tail + 2}` }}>
        {centre && (
          <LiveMap center={centre} zoom={12} size={tileSize} onCredit={setCredit}>
            <FitSeen positions={bounds} maxZoom={14} />
            {/* In front of the marks: where cards are at the family's own spot, the dot is seen inside their ring */}
            {home && <Marker position={home} icon={homeIcon()} interactive={false} zIndexOffset={5000} />}
            <Marks shown={shown} home={home} />
          </LiveMap>
        )}
      </div>
    </Frame>
  );
}
