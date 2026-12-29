/**
 * Where each reading changes level.
 *
 * A reading has four steps past normal, mildest first: a concern, a
 * warning ("caution"), serious, and a crisis ("alert"). In Ziggy's
 * colours they are yellow, amber, orange and red; a theme with two
 * steps draws the first two as its caution and the last two as its
 * alert (toneClass in kit.tsx).
 *
 * The lines are the owner's table of 2026-12-24. Each line is where its step starts,
 * and the step runs until the next one's line. `null` is a step the
 * reading never reaches.
 *
 * These are the LCARS screens' own lines. The plain panes keep theirs
 * (tankLevelClass, powerLevelClass), and the server's alerts feed keeps
 * its own.
 */

import type { Tone } from "./kit";

type Test = (value: number) => boolean;
/** One reading's lines: concern, warning, serious, crisis. */
export type Lines = readonly [concern: Test | null, caution: Test | null, serious: Test | null, alert: Test | null];

const under = (line: number): Test => (value) => value < line;
const over = (line: number): Test => (value) => value > line;
const atLeast = (line: number): Test => (value) => value >= line;
const atMost = (line: number): Test => (value) => value <= line;

export const LINES = {
  /** A battery's charge, percent. */
  battery: [under(50), under(30), under(20), under(10)],
  /** The fresh water tank, percent full. */
  freshWater: [under(50), under(35), under(25), under(15)],
  /** A propane tank, percent full. */
  propane: [under(40), under(30), under(20), under(10)],
  /** A grey or black tank, percent full: worse as it fills. */
  waste: [over(50), over(70), atLeast(80), atLeast(90)],
  /** A load, as a percent of what its circuit can carry. */
  load: [over(50), over(65), over(75), over(90)],
  /** Wind gusts, mph. */
  gusts: [atLeast(20), atLeast(25), atLeast(35), atLeast(45)],
  /** A day's chance of rain, percent. It never passes a warning. */
  rain: [atLeast(50), atLeast(80), null, null],
  /** The outside temperature, °F: worse as it falls to freezing and past. */
  lowTemp: [atMost(40), atMost(36), atMost(32), atMost(28)],
} as const satisfies Record<string, Lines>;

const STEPS: readonly Tone[] = ["concern", "caution", "serious", "alert"];

/** The level a reading is at: its worst step, or normal inside every line. */
export function toneOf(value: number, lines: Lines): Tone {
  for (let step = STEPS.length - 1; step >= 0; step--) if (lines[step]?.(value)) return STEPS[step];
  return "normal";
}

const isWaste = (type: string) => /waste|grey|gray|black|sewage/i.test(type);
const isFuel = (type: string) => /fuel|lpg|propane|gasoline/i.test(type);

/** A tank's level by what it holds: waste, propane, or fresh water. */
export function tankTone(level: number, type: string): Tone {
  return toneOf(level, isWaste(type) ? LINES.waste : isFuel(type) ? LINES.propane : LINES.freshWater);
}

/** Where a tank's crisis range lies on its 0 to 100 scale, for the scale's mark. */
export function tankCrisisRange(type: string): [number, number] {
  return isWaste(type) ? [90, 100] : isFuel(type) ? [0, 10] : [0, 15];
}
/** Where a battery's crisis range lies on its scale. */
export const BATTERY_CRISIS_RANGE: [number, number] = [0, 10];
