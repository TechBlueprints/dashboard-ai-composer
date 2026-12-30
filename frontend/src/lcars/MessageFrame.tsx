/**
 * A message over the whole display (../ScreenMessage.tsx decides when;
 * "message" feed): one frame, with the words in it. Words still being
 * written are RunningText; one sent whole brings its own drawing (`children`).
 *
 * It is lime, the colour of words an LLM makes here, or cyan where they are
 * a person's, passed on: what is said to the dashboard
 * (the kit's rules/colour-ziggy.md).
 *
 * A touchscreen has a Dismiss button in it, and nothing else on it takes the
 * message away. The owner, 2026-12-27, of a joke that a child's touch had
 * closed after ten seconds: "It needs a dismiss pill button I guess".
 *
 * The bottom bar is the time the message still has: blocks that go out from
 * the right, and each says how long is left when it is the last one lit.
 * The owner, the same day: "I did like the blocks for the countdown, although
 * it would be good if the display gave an indication of how long they were for",
 * and of a row of them over the bar: "Couldn't [they] have gone into the
 * bottom bar".
 *
 * It lies over the screen instead of taking its place, so the photos and
 * the map under it go on as they were when it leaves.
 */

import type { ReactNode } from "react";
import {
  ArmFill,
  Frame,
  frameRows,
  RAIL_CAP,
  RAIL_LEAD,
  RailClock,
  RailTitle,
  RunningText,
  type RunningTextData,
  Seg,
  SIDE_ARM,
} from "lcars-ai-composer";
import { type Signal } from "./kit";
import { LcarsScreen, useDisplayScale } from "./kit";
import { type LcarsTheme } from "./kit";

const ROWS = 14;
/** The button's rows, at the foot. */
const KEY_ROWS = 2;

/** What one block of the countdown may stand for, in seconds. */
const STEPS = [5, 10, 15, 20, 30, 60, 120, 300, 600];
const MOST_BLOCKS = 6;

/** The time left, in figures and as blocks of a round length each: the
 *  bottom bar's segments. */
function Countdown({ total, left, about }: { total: number; left: number; about: Signal }) {
  const step = STEPS.find((s) => total / s <= MOST_BLOCKS) ?? total / MOST_BLOCKS;
  const [unit, name] = step >= 60 ? [60, "min"] : [1, "s"];
  return (
    <>
      <Seg width={RAIL_LEAD} />
      <span className="lc-seg reading message-left" role="timer">
        <span className="lc-cap">
          {left >= 120 ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : `${left} s`} left
        </span>
      </span>
      {Array.from({ length: Math.ceil(total / step) }, (_, i) => (
        <span key={i} className={`lc-seg run message-block s-${about} ${i * step < left ? "t-normal" : "t-idle"}`}>
          <span className="lc-cap">{`${Math.round((Math.min(total, (i + 1) * step) / unit) * 10) / 10} ${name}`}</span>
        </span>
      ))}
    </>
  );
}

export function MessageFrame({
  id,
  data,
  sender,
  person,
  time,
  display,
  theme,
  onDismiss,
  children,
}: {
  id: string;
  data: RunningTextData;
  /** Whose words these are, where known; `person`: a person's, not an LLM's. */
  sender?: string;
  person?: boolean;
  /** Seconds it stays in all and until it goes by itself, once that is known. */
  time?: { total: number; left: number };
  display: number;
  theme?: LcarsTheme;
  /** Left out on a display nobody can touch. */
  onDismiss?: () => void;
  /** The words of one that was sent whole. */
  children?: ReactNode;
}) {
  const about = person ? "talk" : "generate";
  const far = useDisplayScale();
  // An upright display is drawn as much smaller as it is narrower than high,
  // as its other screens are (TrailerScreens.tsx): the bars have to fit
  const upright = Math.min(1, window.innerWidth / window.innerHeight);
  const rows = frameRows([ROWS]);
  const words = rows.span(0, ROWS - 1 - (onDismiss ? KEY_ROWS : 0));
  return (
    <LcarsScreen theme={theme} cols="whole" scale={Math.min(display > 1 ? far : 1, upright)}>
      <Frame
        arm="left"
        shade="a"
        about={about}
        rows={rows}
        armWidth={SIDE_ARM}
        top={
          <>
            <Seg width={RAIL_LEAD} />
            <RailTitle>{sender ? `Message from ${sender}` : "Message"}</RailTitle>
            <Seg grow />
            <RailClock />
            <Seg width={RAIL_CAP} />
          </>
        }
        bottom={time ? <Countdown {...time} about={about} /> : <Seg grow />}
      >
        <ArmFill from={2} to={rows.tail + 1} notch />
        {children ? (
          <div className="lc-b message-words" style={{ gridRow: words }}>{children}</div>
        ) : (
          <RunningText key={id} row={words} data={data} />
        )}
        {onDismiss && (
          <div className="lc-b message-foot" style={{ gridRow: rows.span(ROWS - KEY_ROWS, ROWS - 1) }}>
            <button type="button" className="lc-blk lc-key s-talk t-normal message-dismiss" onClick={onDismiss}>Dismiss</button>
          </div>
        )}
      </Frame>
    </LcarsScreen>
  );
}
