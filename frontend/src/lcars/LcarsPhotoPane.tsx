/**
 * A place nearby, LCARS variant of the POI spotlight (rules:
 * the kit's rules/frames.md). Same activities feed and the same wall-clock
 * spotlight, so it shows what the default pane would show.
 *
 * Modelled on the list entry of the credits' Fleet Museum screen: a light
 * strip (name left, number right) over a picture. Here the strip is the
 * place's name, the drive to it and its kind; the picture fills its panel
 * and scrolls slowly across it (LcarsPicture). Nothing is written under
 * it: it had a row for the place's description, or for the caption the
 * house LLM wrote for a family photo, until the evening of 2026-12-24. The
 * owner: "Drop the captioning. It's not working for us", then "on the
 * touchscreen too, but I do appreciate knowing who took it" (who took it is
 * in the bottom bar), and of the descriptions places still had, "drop them
 * on the touchscreen too". The picture has no rows, so the arm beside it is solid, but
 * for two blocks to touch: back and next. A swipe across the picture does
 * the same.
 *
 * A list can take the rows of the picture's lower part for a while, with
 * keys of its own in the arm in place of back and next (`list`: the Cast
 * TVs, TvCast.tsx).
 *
 * Not done: live photos and clips play as stills.
 */

import type { ReactNode } from "react";
import { stepSpotlight, useSpotlight } from "../lib/useSpotlight";
import {
  ArmFill,
  Caption,
  Frame,
  type FrameRows,
  frameRows,
  KeyBlock,
  KeyStrip,
  LcarsPicture,
  PictureCard,
  Seg,
  SIDE_ARM,
  StripLabel,
  StripName,
  StripValue,
  useSwipe,
  type FrameShade,
} from "lcars-ai-composer";
import { Lamp, type Signal } from "./kit";

/** The arm holds two keys and is otherwise solid. It is as wide as every
 *  other arm on the travel screens (SIDE_ARM, the kit's chrome.tsx). */
const ARM_W = SIDE_ARM;
/** The frame's rows: the strip and the picture. */
export const ROWS = 15;
/** Rows of the arm beside the picture's foot for each of Back and Next. */
const KEY_ROWS = 2;

/** Kind of place → its name. */
export const KINDS: Record<string, { name: string }> = {
  restaurant: { name: "Restaurant" },
  outdoor: { name: "Outdoor" },
  kids: { name: "Kids" },
  museum: { name: "Museum" },
  unique: { name: "Unique" },
  memory: { name: "Your photos" },
};

/** Whose picture this is, which is the colour of what names it: one of the
 *  family's own photos is theirs ("talk", cyan), also when it stands for a
 *  place found over the network; a picture fetched with its place is the
 *  network's ("link", green). Owner, 2026-12-24, on green names over family
 *  photos: "all the photos will be family photos so they should align to
 *  Ziggys meaning". */
export function pictureFrom(item: { category?: string; is_memory?: boolean; memory_photo?: boolean }): Signal {
  return item.is_memory || item.memory_photo || item.category === "memory" ? "talk" : "link";
}

/** Of several names joined by ";" (the map's way to give alternatives)
 *  only the first is shown. A year at the end stays. */
export function firstName(name: string): string {
  const parts = name.match(/^(.*?)( · \d{4})?$/);
  return (parts?.[1] ?? name).split(";")[0].trim() + (parts?.[2] ?? "");
}

function driveText(drive?: number | string): string | null {
  if (typeof drive === "number") return `${Math.round(drive)} min drive`;
  return drive || null;
}

export function LcarsPhotoPane({
  arm = "left",
  railLead,
  railEnd,
  foot,
  list,
  shade = "a",
  rows: n = ROWS,
  feed = "activities",
}: {
  /** Which side the frame's arm is on: the screen's outer side, unless an
   *  address asks for another arrangement (LcarsScreen, LCARS_FRAMES). */
  arm?: "left" | "right";
  railLead?: ReactNode;
  railEnd?: ReactNode;
  /** Segments at the right end of the bottom bar. */
  foot?: ReactNode;
  /** What stands over the lower rows of the picture: how many rows, and
   *  their cells (arm and body) from row `first` on. */
  list?: { rows: number; draw: (rows: FrameRows, first: number) => ReactNode } | null;
  shade?: FrameShade;
  /** The frame's rows, where it is lower than on a wide screen: the strip
   *  over the picture is one of them. */
  rows?: number;
  /** Where its places are read from. */
  feed?: string;
}) {
  const { activities, index } = useSpotlight(undefined, feed);
  const place = activities.length > 0 ? activities[index % activities.length] : null;
  const kind = place ? (KINDS[place.category ?? ""] ?? KINDS.unique) : null;
  const drive = driveText(place?.drive_time);

  const swipe = useSwipe(stepSpotlight);

  const rows = frameRows([n]);
  const keys = n - (list ? list.rows : 2 * KEY_ROWS);
  // Who took the picture. Parts that do not fit beside `foot` are left out
  // whole, from the end
  const footer = [place?.photo_source && `Photo · ${place.photo_source}`].filter((part): part is string => !!part);

  return (
    <Frame
      arm={arm}
      shade={shade}
      // What is shown is the dashboard's own pick
      about="generate"
      rows={rows}
      armWidth={ARM_W}
      top={
        // The lamp is at the bar's open end: places fetched over the network
        <>
          {railLead}
          {arm === "right" && <Lamp feed={feed} signal="link" />}
          <Seg grow />
          {arm === "left" && <Lamp feed={feed} signal="link" />}
          {railEnd}
        </>
      }
      bottom={
        <>
          {/* The bar's own colour under the corner's inner curve, then the keys */}
          {arm === "left" && <Seg width="var(--ri)" />}
          <KeyStrip />
          {/* With the arm on the right the bar ends at the corner, where a
              key must not stand: the keys come before the credit */}
          {arm === "right" && foot}
          <Seg grow fit>
            {footer.map((part) => (
              <Caption key={part}>{part}</Caption>
            ))}
          </Seg>
          {arm === "left" && foot}
        </>
      }
    >
      <ArmFill from={2} to={rows.at(keys)} notch />
      {list ? (
        list.draw(rows, keys)
      ) : (
        <>
          <KeyBlock row={rows.span(keys, keys + KEY_ROWS - 1)} onPress={() => stepSpotlight(-1)}>
            Back
          </KeyBlock>
          <KeyBlock row={rows.span(keys + KEY_ROWS, n - 1)} onPress={() => stepSpotlight(1)}>
            Next
          </KeyBlock>
        </>
      )}
      {/* The strip and the picture are one piece, its top corners swept as the
          frame's corner is (the kit's PictureCard) */}
      <PictureCard row={rows.span(0, (list ? keys : n) - 1)} about={place ? pictureFrom(place) : undefined}>
        <div className="lc-strip">
          <StripName key={`${place?.name}|${drive}|${kind?.name}`} about={place ? pictureFrom(place) : undefined}>
            {firstName(place?.name ?? "Awaiting places")}
          </StripName>
          {drive && <StripValue>{drive}</StripValue>}
          {kind && place && <StripLabel about={pictureFrom(place)}>{kind.name}</StripLabel>}
        </div>
        <div
          className={`lc-panel lc-pic ${place ? `s-${pictureFrom(place)}` : ""}`}
          {...swipe}
          // Here a swipe is the next place, not the layout's next screen (LayoutEngine)
          onTouchStart={(e) => e.stopPropagation()}
        >
          <LcarsPicture src={place?.photo_url} />
        </div>
      </PictureCard>

    </Frame>
  );
}
