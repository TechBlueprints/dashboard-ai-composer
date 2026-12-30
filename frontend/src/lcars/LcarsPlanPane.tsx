/**
 * The day's plan, LCARS variant of the agenda pane (rules:
 * the kit's rules/frames.md). Same itinerary feed, and the agenda pane's own
 * rules for what is next, what is over and when the plans are stale.
 *
 * The frame has two groups of rows, with the same gap between them as
 * between any two rows (see `rows` below for why there is no wider break):
 *  - the park, two rows under one arm block: a strip with the park's
 *    name and its hours, then a row of notes (early and extended hours,
 *    the park reservation). Anything wrong with the plans is that row's
 *    status line: no reservation, a sign-in needed, plans gone stale.
 *  - the schedule: one row per booking, its time in the arm block and
 *    its name as a status line. The next booking is the active row: it
 *    is two rows tall and carries the countdown. A booking that needs
 *    something is two rows tall as well, and says what in a readout.
 *    Rows the day does not use are solid arm, down into the bottom
 *    corner.
 * The top bar names the day of the trip; the bottom bar carries the trip
 * and when the plans were last read.
 *
 * A day too full for the frame leaves something out and says so in the
 * bottom bar ("2 earlier", "3 more later"). On a screen that is touched
 * the bar then has a key, `View`: a touch on it, or on the plan, has the
 * screen give the plan the whole column (`view`; LcarsMock), where `Close`
 * stands in its place. The owner, 2026-12-26: "the ones too dense, it
 * would be good if they were clickable to see".
 */

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useFeed } from "../lib/useFeed";
import {
  STALE_MS,
  clock,
  countdown,
  details,
  span,
  type AgendaItem,
  type ItineraryData,
} from "../panes/AgendaPane";
import {
  ArmBlock,
  ArmFill,
  Caption,
  FitLine,
  Frame,
  frameRows,
  Readout,
  type FrameShade,
  type RowDemand,
  Seg,
  SIDE_ARM,
  StatusLine,
  StripName,
  StripValue,
} from "lcars-ai-composer";
import { Lamp, type Tone } from "./kit";
import { nowDate } from "./clock";
import { RefreshSeg, ViewSeg } from "./kit";

export type Itinerary = ItineraryData & {
  total_days?: number;
  day: (NonNullable<ItineraryData["day"]> & { number?: number }) | null;
};

type Line = { line: string; tone?: Tone };

/** The arm: a column of labels and times, as wide as every other arm on
 *  the travel screens (SIDE_ARM, the kit's chrome.tsx). The board's map, which stands
 *  under the plan on a second display, takes its arm's width from here. */
export const LABEL_W = SIDE_ARM;
/** Rows in the frame: the park's, then the schedule's. */
const PARK_ROWS = 2;
/** Rows of the whole frame when nothing says otherwise: the park's two
 *  and six of schedule. */
const DEFAULT_ROWS = 8;
/** A booking this close needs to be seen. */
const SOON_MIN = 30;

const STATUS_LINE: Record<string, Line> = {
  // Signing in is for a person to do
  signin_needed: { line: "Plans need sign-in", tone: "await" },
  // The check not getting through is serious; the plans shown are the last read
  blocked: { line: "Plans check blocked", tone: "serious" },
  error: { line: "Plans check failed", tone: "serious" },
};

/** "8 AM – 8 PM, Early Entry 7:30 AM" → "Open 8 AM – 8 PM", "Early 7:30 AM". */
function hoursParts(hours?: string): string[] {
  return (hours ?? "")
    .split(/,\s*/)
    .filter(Boolean)
    .map((part, i) => {
      if (i === 0) return `Open ${part}`;
      const m = part.match(/^(\D+?)\s+(\d.*)$/);
      return m ? `${m[1].split(/\s+/)[0]} ${m[2]}` : part;
    });
}

/** A booking's notes, part by part: the parts that fit beside the name
 *  show, whole; the rest are left out. */
function Notes({ text, lead }: { text: string; lead?: boolean }) {
  return (
    <span className={`lc-notes ${lead ? "lead" : ""}`}>
      {text
        .split(" · ")
        .filter(Boolean)
        .map((part, i) => (
          <span key={i}>{part}</span>
        ))}
    </span>
  );
}

function asOfText(checked: Date, now: Date): string {
  const time = checked.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const old = now.getTime() - checked.getTime() > 6 * 24 * 60 * 60 * 1000;
  const day = checked.toLocaleDateString([], old ? { month: "short", day: "numeric" } : { weekday: "short" });
  return `As of ${day} ${time}`;
}

/** The time, looked at again every 15 s. */
export function useNow(): Date {
  const [now, setNow] = useState(nowDate);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(nowDate()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

const minuteOf = (now: Date) => now.getHours() * 60 + now.getMinutes();
const over = (item: AgendaItem, minute: number) => {
  const s = span(item);
  return s != null && minute >= s[1];
};

/** The rows the plan needs now: the park's two, then what is still to
 *  come today (the next booking and one that needs something take two
 *  rows each) and one booking that is over, to see where the day is.
 *  With nothing left to come it needs one row of schedule. It is urgent
 *  while a booking is within half an hour or needs something done. */
export function planDemand(data: Itinerary | null, now: Date): RowDemand {
  const minute = minuteOf(now);
  const items = data?.day?.items ?? [];
  const ahead = items.filter((i) => !over(i, minute));
  const next = ahead.find((i) => span(i) != null);
  const tall = (item: AgendaItem) => (item === next || item.warning ? 2 : 1);
  const need = (list: AgendaItem[]) => list.reduce((sum, i) => sum + tall(i), 0);
  const past = items.length - ahead.length;
  const start = next ? span(next)![0] : null;
  return {
    min: PARK_ROWS + (next ? 2 : 1),
    want: PARK_ROWS + Math.max(1, need(ahead) + (past > 0 ? 1 : 0)),
    max: PARK_ROWS + Math.max(1, need(items)),
    urgent: ahead.some((i) => i.warning) || (start != null && start - minute <= SOON_MIN),
  };
}

export const usePlanDemand = (): RowDemand => planDemand(useFeed<Itinerary>("itinerary"), useNow());

/** The rows the plan uses when it has a column to itself (`roomy`): the
 *  park's two, and two for every booking not yet over. */
export function planRoomyRows(data: Itinerary | null, now: Date): number {
  const minute = minuteOf(now);
  const items = data?.day?.items ?? [];
  return PARK_ROWS + Math.max(1, items.reduce((sum, i) => sum + (over(i, minute) ? 1 : 2), 0));
}
export const usePlanRoomyRows = (): number => planRoomyRows(useFeed<Itinerary>("itinerary"), useNow());

export function LcarsPlanPane({
  arm = "left",
  shade = "b",
  rows: frameRowCount = DEFAULT_ROWS,
  touch = true,
  roomy = false,
  view,
  railLead,
  railEnd,
  feed = "itinerary",
}: {
  /** Which side the frame's arm is on: the screen's outer side. */
  arm?: "left" | "right";
  shade?: FrameShade;
  /** Rows of the whole frame: the park's (two, or one on a day too full
   *  for the frame), the rest schedule. */
  rows?: number;
  /** A screen nobody touches (a television) has no control to press. */
  touch?: boolean;
  /** A column to itself: while the day fits, every booking still to come
   *  has two rows, its name over its notes. */
  roomy?: boolean;
  /** The screen can show the plan with more room: whether it does now,
   *  and the calls that ask for it and end it. */
  view?: { open: boolean; onOpen: () => void; onClose: () => void };
  /** The screen's title or its clock, when this frame's top bar is the
   *  screen's top rail: at the bar's start and at its end. */
  railLead?: ReactNode;
  railEnd?: ReactNode;
  /** Where the plans are read from. */
  feed?: string;
}) {
  const data = useFeed<Itinerary>(feed);
  const now = useNow();

  const day = data?.day ?? null;
  const asOf = data?.as_of ? new Date(data.as_of) : null;
  const checked = asOf && !isNaN(asOf.getTime()) ? asOf : null;
  const stale = checked != null && now.getTime() - checked.getTime() > STALE_MS;
  const parks = day?.parks ?? [];

  // ---- The park: its name and hours, then notes ----
  const head = !data ? "Park" : parks.length > 0 ? parks.join(" · ") : day?.label || "Today";
  const [open, ...otherHours] = parks.length > 0 ? hoursParts(day?.park_hours) : [];
  const parkNotes = [...otherHours, day?.park_reservation === true && parks.length > 0 && "Entry reserved"].filter(Boolean);
  // What is wrong, if anything: the worst first
  const failing: Line | undefined = !data
    ? { line: "Awaiting the plans", tone: "idle" }
    : data.unreadable
      ? { line: "Plan file unreadable", tone: "alert" }
      : (STATUS_LINE[data.status ?? ""] ??
        (!day
          ? { line: "No plans for today", tone: "idle" }
          : parks.length === 0
            ? { line: "No park planned", tone: "idle" }
            : day.park_reservation === false
              ? { line: "No park reservation", tone: "alert" }
              : stale && checked
                ? { line: asOfText(checked, now), tone: "concern" }
                : undefined));

  // ---- The schedule ----
  const planned = day?.items ?? [];
  // Lightning Lane times change most: stale plans leave them out
  const items = stale ? planned.filter((i) => i.type !== "lightning_lane") : planned;
  const hidden = planned.length - items.length;

  const minute = minuteOf(now);
  const isPast = (item: AgendaItem) => over(item, minute);
  const next = items.find((i) => span(i) != null && !isPast(i));
  // While the day fits, the next booking and one that needs something are
  // two rows tall and the park has a row of notes. A day too full for the
  // frame gives way in this order, so that no booking still to come is
  // left out while something lesser is on the screen:
  //   what is over goes; then fold 1, those bookings take one row each,
  //   the countdown beside the name; then fold 2, the park's notes go
  //   (not while that row says what is wrong); and only then the end of
  //   the day is left out and counted in the bottom bar.
  const parkRowsAt = (fold: number) => (fold >= 2 && !failing ? 1 : PARK_ROWS);
  const capacityAt = (fold: number) => Math.max(1, frameRowCount - parkRowsAt(fold));
  // Fold -1 is the roomy frame's: two rows for everything not yet over.
  const heightAt = (item: AgendaItem, fold: number) =>
    fold < 0 ? (isPast(item) ? 1 : 2) : fold === 0 && (item === next || item.warning) ? 2 : 1;
  const shown = [...items];
  const need = (fold: number) => shown.reduce((sum, i) => sum + heightAt(i, fold), 0);
  let earlier = 0;
  let fold = roomy && need(-1) <= capacityAt(-1) ? -1 : 0;
  while (fold === 0 && need(0) > capacityAt(0) && shown.some(isPast)) {
    shown.splice(shown.findIndex(isPast), 1);
    earlier += 1;
  }
  while (fold >= 0 && fold < 2 && need(fold) > capacityAt(fold)) fold += 1;
  let later = 0;
  while (need(fold) > capacityAt(fold) && shown.length > 1) {
    shown.pop();
    later += 1;
  }
  const parkRows = parkRowsAt(fold);
  const ROWS = capacityAt(fold);
  // Something of the day is not on the screen: bookings, or the park's notes
  const leftOut = earlier > 0 || later > 0 || (parkRows < PARK_ROWS && parkNotes.length > 0);
  // Then a touch on the plan asks for more room, as its key does
  const opens = touch && view && !view.open && leftOut ? { onClick: view.onOpen } : undefined;
  const height = (item: AgendaItem) => heightAt(item, fold);

  // One run of rows, the park's and then the schedule's, with no wider
  // break between them: the break made the one gap in this arm that was 26
  // px where every other gap on the travel screens is 11. The owner,
  // 2026-12-26, of the arms: "Why they have strangely different padding is
  // making it worse", and asked whether that gap was the spot: "yes it's
  // the pink bar".
  const rows = frameRows([parkRows + ROWS]);
  const row0 = parkRows;
  let at = 0;
  const placed = shown.map((item) => {
    const start = at;
    at += height(item);
    return { item, start, end: at - 1 };
  });

  const viewKey = !!(touch && view && (view.open || leftOut));
  const missing = [
    earlier > 0 && `${earlier} earlier`,
    later > 0 && `${later} more later`,
    hidden > 0 && `${hidden} Lightning Lane ${hidden === 1 ? "time" : "times"} not shown`,
  ].filter(Boolean);
  // Stale plans say so in the park's row instead
  const read = checked && !stale ? asOfText(checked, now) : "";
  const whole = [...missing, read].filter(Boolean).join(" · ");
  // Where the bar has no room for all of it beside its keys, when the
  // plans were read gives way to what is missing: never a cut note. Found
  // by measuring the drawn bar, once for each wording.
  const wording = `${whole}|${viewKey}`;
  const [tooLong, setTooLong] = useState("");
  const notes = tooLong === wording && missing.length > 0 ? missing.join(" · ") : whole;
  const notesRef = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const seg = notesRef.current?.closest(".lc-seg");
    const bar = seg?.parentElement;
    if (!seg || !bar || notes !== whole || !read || missing.length === 0) return;
    if (seg.getBoundingClientRect().right > bar.getBoundingClientRect().right + 0.5) setTooLong(wording);
  });

  // In the screen's top rail the bar has the title or the clock as well,
  // and room for the day alone
  const inRail = railLead != null || railEnd != null;
  const tripDay = day?.number && data?.total_days ? `Day ${day.number} of ${data.total_days}` : "";
  const dayName = inRail && tripDay ? tripDay : ["Itinerary", tripDay].filter(Boolean).join(" · ");
  const empty = !data ? "" : hidden > 0 ? "Nothing else planned today" : day ? "Nothing booked today" : "";

  return (
    <Frame
      arm={arm}
      shade={shade}
      about="mission"
      rows={rows}
      armWidth={LABEL_W}
      top={
        arm === "left" ? (
          <>
            {railLead}
            <Seg grow fit={inRail}>
              <Caption>{dayName}</Caption>
            </Seg>
            <Seg width="2.2vh" />
            <Lamp feed={feed} signal="talk" />
            {railEnd}
          </>
        ) : (
          <>
            {/* Plans come from a person: someone telling the dashboard */}
            <Lamp feed={feed} signal="talk" />
            <Seg width="2.2vh" />
            {railLead}
            <Seg grow fit={inRail}>
              <Caption>{dayName}</Caption>
            </Seg>
            {railEnd}
          </>
        )
      }
      bottom={
        <>
          <Seg grow fit>
            {data?.trip_name && <Caption>{data.trip_name}</Caption>}
          </Seg>
          {touch && <RefreshSeg feed={feed} />}
          {viewKey && view && <ViewSeg open={view.open} onPress={view.open ? view.onClose : view.onOpen} />}
          {/* Always there: with the arm on the right this segment is the
              one that joins the corner, and a key must not */}
          <Seg width={notes ? undefined : "var(--ri)"}>
            {notes && (
              <Caption>
                <span ref={notesRef}>{notes}</span>
              </Caption>
            )}
          </Seg>
        </>
      }
    >
      <ArmBlock
        row={rows.span(0, parkRows - 1)}
        kind="label"
        tall={parkRows > 1}
        state={failing?.tone === "idle" ? "normal" : failing?.tone}
      >
        Park
      </ArmBlock>
      <div className="lc-b lc-strip" style={{ gridRow: rows.at(0) }} {...opens}>
        <StripName key={head}>{head}</StripName>
        {open && <StripValue>{open}</StripValue>}
      </div>
      {parkRows > 1 && (
        <div className="lc-b lc-row" style={{ gridRow: rows.at(1) }} {...opens}>
          {failing && <StatusLine state={failing.tone}>{failing.line}</StatusLine>}
          <Notes text={parkNotes.join(" · ")} lead={!failing} />
        </div>
      )}

      {placed.map(({ item, start, end }, i) => {
        const s = span(item);
        const isNext = item === next;
        // A booking that needs something is waiting on a person
        // The next one is lit only once it is at hand: under way, or due
        // within half an hour. Hours ahead it is marked by its countdown.
        const atHand = isNext && s != null && s[0] - minute <= SOON_MIN;
        const tone: Tone = item.warning ? "await" : isPast(item) ? "idle" : atHand ? "active" : "normal";
        // It says what it needs in a readout; a confirmed one says nothing
        const detail = details(item, parks);
        const warning = item.warning ? (typeof item.warning === "string" ? item.warning : "Needs booking") : null;
        const row = rows.span(row0 + start, row0 + end);
        return [
          // Every booking is the plan's colour; the one at hand is lit
          <ArmBlock
            key={`a-${i}`}
            row={row}
            kind="label"
            state={tone}
            tall={end > start}
          >
            {item.time ? clock(item.time) : "Any time"}
          </ArmBlock>,
          end > start ? (
            <div key={`b-${i}`} className="lc-b lc-next" style={{ gridRow: row }} {...opens}>
              <div className="lc-row">
                <FitLine key={item.name} min={0.5} state={tone === "active" ? "normal" : tone}>
                  {item.name ?? ""}
                </FitLine>
              </div>
              <div className="lc-row">
                <Notes text={detail} lead />
                {warning && <Readout state="await">{warning}</Readout>}
                {isNext && s && <Readout>{minute < s[0] ? countdown(s[0] - minute) : "Now"}</Readout>}
              </div>
            </div>
          ) : (
            <div key={`b-${i}`} className="lc-b lc-row" style={{ gridRow: row }} {...opens}>
              <FitLine key={item.name} min={0.5} state={tone === "active" ? "normal" : tone}>
                  {item.name ?? ""}
                </FitLine>
              {/* On a folded day the readouts ride in the booking's one row */}
              {warning && <Readout state="await">{warning}</Readout>}
              {isNext && s && <Readout>{minute < s[0] ? countdown(s[0] - minute) : "Now"}</Readout>}
              <Notes text={detail} />
            </div>
          ),
        ];
      })}

      {placed.length === 0 && empty && (
        <div className="lc-b lc-row" style={{ gridRow: rows.at(row0) }}>
          <StatusLine state="idle">{empty}</StatusLine>
        </div>
      )}
      {at < ROWS && <ArmFill from={rows.at(row0 + at)} to={rows.tail + 1} />}
    </Frame>
  );
}
