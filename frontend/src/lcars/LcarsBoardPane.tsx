/**
 * The photo board: a second display's screen. The owner, 2026-12-24: "a photo
 * grid that's not a grid but a bunch of cards of varying sizes, with the
 * map on one side, the agenda on the other side, a featured photo which is
 * larger than the rest that cycles and the individual card elements cycle
 * in and out too with other photos from the area"; and of the catalogue it
 * replaces: "The photos should be the focus, the caption should be small
 * under them not next to them". A card had such a caption, written by the
 * house LLM, until that evening: "Drop the captioning. It's not working
 * for us." The map was a card here at first; since
 * the same evening it is a frame of its own under the plan
 * (LcarsBoardMapPane), and the photos have its room.
 *
 * One C frame, drawn at half the kiosk's size on a 4K television
 * (LcarsScreen, scale). Its body is a lattice of eight by five on which the
 * cards have several sizes: one featured, which has half the board, two
 * large, two tall and eight small. A 1080 px display has a coarser one. A
 * card is a thin strip (its number on the map, its name) over its picture,
 * and nothing else: no caption. No text is set on a picture.
 *
 * What the cards show, and the clock they change by, is useBoardState. The
 * screen calls it once and hands it to the board and to the map.
 *
 * What is shown: the family's photos of the area (the feed area-photos, up
 * to a thousand, which arrive before the map has named them) with a place from
 * the activities feed after every five. Without area-photos it is the
 * activities list alone. The board goes down that list. Every six seconds
 * one card takes the next picture, each card in its turn, and every thirty
 * the featured one does. A card takes, of the next few pictures, the one
 * whose shape fits it best, so an upright photo goes to the tall card and
 * less of every picture is cropped.
 *
 * A television is not touched, so there are no controls.
 *
 * Not done: live photos and clips play as stills.
 */

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useFeed } from "../lib/useFeed";
import type { SpotlightActivity } from "../lib/useSpotlight";
import {
  boardLattice,
  PictureBoard,
  type BoardCard,
  type FrameShade,
  ArmFill,
  Caption,
  Frame,
  frameRows,
  KeyStrip,
  RAIL_CAP,
  RAIL_END,
  RAIL_LEAD,
  RailClock,
  RailTitle,
  Seg,
  SIDE_ARM,
} from "lcars-ai-composer";
import { Lamp } from "./kit";
import { firstName, KINDS, pictureFrom } from "./LcarsPhotoPane";
import { displayScale } from "./kit";

/** Nothing is written on the arm. It is as wide as every other arm on the
 *  travel screens (SIDE_ARM, the kit's chrome.tsx): the plan's and the map's beside
 *  it, and the kiosk's photo frame. */
const ARM_W = SIDE_ARM;
/** How long the featured picture is shown. */
const FEATURED_SECONDS = 30;
/** One card takes its next picture this often, each card in its turn. */
const CARD_STEP_SECONDS = 6;
/** A place from the activities feed comes after this many family photos. */
const PLACE_EVERY = 6;
/** A card chooses from this many of the pictures that come next. */
const LOOK_AHEAD = 5;
/** A picture passed over for its shape counts this much better each time,
 *  so none waits long. */
const PASSED_OVER = 0.2;
/** How long a card's number is lit after it takes a new picture. */

/** How long the board waits for the family photos before it starts on the
 *  places alone: their list is the longer one and arrives second. */
const PHOTOS_WAIT_MS = 4000;
/** The shape of a picture nothing is known about: a camera's 4 to 3. */
const USUAL_RATIO = 4 / 3;

export interface Item extends SpotlightActivity {
  id?: string;
  /** Width over height. */
  ratio?: number;
}

interface AreaPhotos {
  location_name?: string;
  matching?: number;
  pending?: number;
  photos?: Item[];
}

interface ActivitiesData {
  location_name?: string;
  activities?: Item[];
}

/** The board's places are the kit's (PictureBoard): thirteen on a 4K
 *  television, seven on a 1080 px display, whose type is a larger share of
 *  the screen. */
const LAYOUT = displayScale() > 0.6 ? "compact" : "large";
const { slots: SLOTS, turns: TURNS } = boardLattice(LAYOUT);
/** How long a card keeps its picture. */
const CARD_SECONDS = TURNS.length * CARD_STEP_SECONDS;

const query = new URLSearchParams(window.location.search);
/** &pos=N on the address holds the board at the Nth picture of the list
 *  (from 0) and stops the changes, to look at one set for as long as it
 *  takes. */
const HELD_AT = (() => {
  const n = Number(query.get("pos"));
  return query.has("pos") && Number.isInteger(n) && n >= 0 ? n : null;
})();
const POSITION_KEY = "lcars-board-position";

export const keyOf = (item: Item) => item.photo_url ?? item.name ?? "";

/** The list the board goes down: family photos, and after every five a
 *  place. With only one of the two, that one. */
function itemAt(n: number, photos: Item[], places: Item[]): Item | null {
  if (photos.length === 0 && places.length === 0) return null;
  if (places.length === 0) return photos[n % photos.length];
  if (photos.length === 0) return places[n % places.length];
  const turn = Math.floor(n / PLACE_EVERY);
  if (n % PLACE_EVERY === PLACE_EVERY - 1) return places[turn % places.length];
  return photos[(n - turn) % photos.length];
}

/** Shapes of pictures the feed gave no shape for, once they have loaded. */
const measured = new Map<string, number>();
const loading = new Set<string>();

/** Fetch a picture before it is due, so that it is there when its card
 *  changes, and note its shape. */
function preload(item: Item) {
  const url = item.photo_url;
  if (!url || loading.has(url)) return;
  loading.add(url);
  const img = new Image();
  img.onload = () => {
    if (img.naturalWidth > 0 && img.naturalHeight > 0) measured.set(url, img.naturalWidth / img.naturalHeight);
  };
  img.src = url;
}

const ratioOf = (item: Item) => item.ratio ?? measured.get(item.photo_url ?? "") ?? USUAL_RATIO;

interface Board {
  /** The next place in the list. */
  pos: number;
  /** The pictures that come next, and how often each was passed over. */
  ahead: Array<{ item: Item; passed: number }>;
  /** What each card shows. */
  cards: Array<Item | null>;
  /** When each card last took a picture, 0 for the first. */
  since: number[];
  turn: number;
}

/** The cards' pictures, changing by the clock. */
function useBoard(photos: Item[], places: Item[]): { cards: Array<Item | null>; since: number[] } {
  const board = useRef<Board | null>(null);
  if (!board.current) {
    let pos = HELD_AT ?? 0;
    if (HELD_AT == null) {
      try {
        pos = Math.max(0, Number(window.localStorage.getItem(POSITION_KEY)) || 0);
      } catch {
        /* no storage: from the start */
      }
    }
    board.current = { pos, ahead: [], cards: SLOTS.map(() => null), since: SLOTS.map(() => 0), turn: 0 };
  }
  const lists = useRef({ photos, places });
  lists.current = { photos, places };
  const [, redraw] = useState(0);

  useEffect(() => {
    const b = board.current!;
    const total = () => lists.current.photos.length + lists.current.places.length;

    /** Keep the next few pictures at hand, fetched. */
    const lookAhead = () => {
      for (let tries = 0; b.ahead.length < LOOK_AHEAD && tries < LOOK_AHEAD * 4; tries++) {
        const item = itemAt(b.pos, lists.current.photos, lists.current.places);
        if (!item) return;
        b.pos += 1;
        if (!item.photo_url || b.ahead.some((a) => keyOf(a.item) === keyOf(item))) continue;
        preload(item);
        b.ahead.push({ item, passed: 0 });
      }
    };

    /** Give a card the picture that fits it best of those that come next
     *  and are not on the board already. */
    const fill = (slot: number, at: number): boolean => {
      lookAhead();
      const shown = new Set(b.cards.filter(Boolean).map((c) => keyOf(c!)));
      const want = Math.log(SLOTS[slot].ratio);
      let best = -1;
      let bestScore = Infinity;
      b.ahead.forEach((a, i) => {
        if (shown.has(keyOf(a.item))) return;
        const score = Math.abs(Math.log(ratioOf(a.item)) - want) - PASSED_OVER * a.passed;
        if (score < bestScore) {
          best = i;
          bestScore = score;
        }
      });
      if (best < 0) return false;
      const [taken] = b.ahead.splice(best, 1);
      b.ahead.forEach((a, i) => {
        if (i < best) a.passed += 1;
      });
      b.cards[slot] = taken.item;
      b.since[slot] = at;
      lookAhead();
      if (HELD_AT == null) {
        try {
          // What is at hand has not been shown: a reload starts with it
          window.localStorage.setItem(POSITION_KEY, String(Math.max(0, b.pos - b.ahead.length)));
        } catch {
          /* no storage */
        }
      }
      return true;
    };

    let cardStep = Math.floor(Date.now() / (CARD_STEP_SECONDS * 1000));
    let featuredStep = Math.floor(Date.now() / (FEATURED_SECONDS * 1000));
    const started = Date.now();
    const tick = () => {
      const now = Date.now();
      if (total() === 0 || (lists.current.photos.length === 0 && now - started < PHOTOS_WAIT_MS)) return;
      let changed = false;
      // Cards with nothing yet: the first pictures, or a list that has grown
      b.cards.forEach((card, slot) => {
        if (!card && fill(slot, 0)) changed = true;
      });
      if (HELD_AT == null) {
        const featured = Math.floor(now / (FEATURED_SECONDS * 1000));
        const step = Math.floor(now / (CARD_STEP_SECONDS * 1000));
        if (featured !== featuredStep) {
          featuredStep = featured;
          if (fill(0, now)) changed = true;
        }
        if (step !== cardStep) {
          cardStep = step;
          // Not in the second the featured picture changes: one at a time
          if (step * CARD_STEP_SECONDS !== featured * FEATURED_SECONDS) {
            const slot = TURNS[b.turn % TURNS.length];
            b.turn += 1;
            if (fill(slot, now)) changed = true;
          }
        }
      }
      if (changed) redraw((n) => n + 1);
    };
    tick();
    const timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, []);

  return { cards: board.current.cards, since: board.current.since };
}

/** "14 min", for a place with a drive to it. */
function driveText(drive?: number | string): string | null {
  if (typeof drive === "number") return `${Math.max(1, Math.round(drive))} min`;
  return drive ? drive.replace(/\s*drive$/i, "") : null;
}

/** A card's name for the map's mark of it (the kit's link.ts): a touch on
 *  the mark lights the card. `place` is the card's place on the board,
 *  from 0. */
export const cardName = (place: number) => `board-card-${place}`;

/** Who took a card's picture, as its feed names them: the family member
 *  whose library the photo is in, or the service a place's picture was
 *  fetched from. Nothing when the feed knows no more than "the library". */
function takenBy(source?: string): string | null {
  return source && !/^(immich|memory)$/i.test(source) ? source : null;
}

/** One card as the kit's board draws it: a thin strip (its number, its name,
 *  who took the picture) and its picture. Each card names who took its own
 *  picture: the owner, 2026-12-24, of one list of names in the frame's
 *  bottom bar, "One credit under all the photos doesn't tell me who took
 *  which one". Its colour says whose picture it is: the family's own, or
 *  one fetched with its place (pictureFrom). While its mark on the map is
 *  touched its number is lit as well, and its picture has a lit edge. */
function cardOf(item: Item, place: number, since: number): BoardCard {
  const slot = SLOTS[place];
  const roomy = slot.size === "featured" || slot.size === "large";
  const by = takenBy(item.photo_source);
  const from = pictureFrom(item);
  // A family photo's credit says what "Your photos" would
  const family = from === "talk" && (item.category ?? "memory") === "memory";
  return {
    id: cardName(place),
    name: firstName(item.name ?? ""),
    picture: { src: item.photo_url ?? "" },
    value: driveText(item.drive_time) ?? undefined,
    credit: by ? (roomy ? `Photo · ${by}` : by) : undefined,
    kind: family && by ? undefined : (KINDS[item.category ?? ""] ?? KINDS.unique).name,
    about: from,
    since,
  };
}

/** What the board shows: the lists it goes down, and the picture on each
 *  card now, which the map marks (LcarsBoardMapPane). */
export interface BoardState {
  /** The feeds they are from. */
  feeds: BoardFeeds;
  photos: Item[];
  places: Item[];
  /** What each card shows; a card's number is its place here, from 1. */
  shown: Array<Item | null>;
  /** When each card last took a picture, 0 for the first. */
  since: number[];
  area: AreaPhotos | null;
  /** Where all this is. */
  place?: string;
}

export interface BoardFeeds {
  photos: string;
  places: string;
}

/** The board's state. Called once, by the screen that holds the board and
 *  its map (LcarsMock, SecondDisplay): the clock the cards change by is in
 *  here. */
export function useBoardState(from: BoardFeeds = { photos: "area-photos", places: "activities" }): BoardState {
  const area = useFeed<AreaPhotos>(from.photos);
  const activities = useFeed<ActivitiesData>(from.places);

  const photos = useMemo(() => (area?.photos ?? []).filter((p) => p.photo_url), [area]);
  // With the photo list, the activities feed gives the places only: its own
  // family photos are in that list too
  const places = useMemo(() => {
    const seen = new Set<string>();
    return (activities?.activities ?? []).filter((a) => {
      if (!a.photo_url || (photos.length > 0 && (a.is_memory || a.category === "memory"))) return false;
      const name = a.name ?? "";
      if (seen.has(name)) return false;
      seen.add(name);
      return true;
    });
  }, [activities, photos.length]);

  const { cards, since } = useBoard(photos, places);
  // A card shows what the lists say of its picture now: a name from the map
  // that has arrived since the card took it is drawn at once
  const latest = useMemo(() => new Map([...photos, ...places].map((i) => [keyOf(i), i])), [photos, places]);
  const shown = cards.map((card) => (card ? (latest.get(keyOf(card)) ?? card) : null));

  const place = area?.location_name || activities?.location_name;
  return { feeds: from, photos, places, shown, since, area, place };
}

export function LcarsBoardPane({
  board,
  arm = "left",
  shade = "a",
  railLead = (
    <>
      {/* After the corner a run of bar; at the bar's open end, a cap */}
      <Seg width={arm === "right" ? RAIL_CAP : RAIL_LEAD} />
      <RailTitle>Places nearby</RailTitle>
    </>
  ),
  railEnd = (
    <>
      <RailClock />
      {/* With the arm on the right the bar runs on into its corner */}
      {arm === "right" && <Seg width={RAIL_END} />}
    </>
  ),
}: {
  board: BoardState;
  /** The arm is on the screen's outer side, the left. On the right it
   *  stands beside the column's arms (LcarsScreen, LCARS_FRAMES). */
  arm?: "left" | "right";
  shade?: FrameShade;
  /** The screen's title, at the start of the top bar, and the clock, at its end. */
  railLead?: ReactNode;
  railEnd?: ReactNode;
}) {
  const { feeds, photos, shown, since } = board;

  const rows = frameRows([1]);
  // Who took each picture is on its card
  const footer = photos.length > 0 ? `${photos.length} family photos` : "";

  return (
    <Frame
      arm={arm}
      shade={shade}
      // What is shown is the dashboard's own pick
      about="generate"
      rows={rows}
      armWidth={ARM_W}
      top={
        // The lamp is at the bar's open end: photos and places fetched over
        // the network. The clock is the last thing in this frame's rail.
        <>
          {railLead}
          <Seg grow />
          <Lamp feed={photos.length > 0 ? feeds.photos : feeds.places} signal="link" />
          {railEnd}
        </>
      }
      bottom={
        <>
          {/* The bar's own colour under the corner's inner curve, then the keys */}
          {arm === "left" && <Seg width="var(--ri)" />}
          <KeyStrip />
          <Seg grow>{footer && <Caption>{footer}</Caption>}</Seg>
        </>
      }
    >
      <ArmFill from={2} to={rows.tail + 1} />
      <PictureBoard
        row={rows.at(0)}
        pan={[FEATURED_SECONDS, CARD_SECONDS]}
        data={{ layout: LAYOUT, cards: shown.map((item, i) => (item ? cardOf(item, i, since[i]) : null)) }}
      />
    </Frame>
  );
}
