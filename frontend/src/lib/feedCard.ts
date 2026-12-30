/**
 * What a feed says of itself: how old its data may be, the unit of each field
 * and the one people read, and the line a reading changes its level at. The
 * server keeps it (server/providers/cards.py and lines.json, the one table of
 * lines) and sends it with the feed as `card`; no pane has a line, an age or a
 * unit of its own.
 *
 * A reading whose unit is not known, or not one of those below, has no figure
 * and no level: nothing is guessed.
 */

/** Mildest first. */
export const STEPS = ["concern", "warning", "serious", "crisis"] as const;
export type Step = (typeof STEPS)[number];
/** The level a reading is at: its worst step, or normal inside every line. */
export type Level = "normal" | Step;

type Sign = "<" | "<=" | ">" | ">=";
export interface Line {
  /** The unit of the numbers in it; a reading in another is changed to it. */
  unit?: string;
  /** Rounded to a whole number first, as it is shown. */
  round?: boolean;
  /** Where each step starts. One that is not there is never reached. */
  steps: Partial<Record<Step, [Sign, number]>>;
}

export interface CardField {
  unit?: string;
  /** The unit people read it in. */
  shown?: string;
  /** Its line's name; or, by what the item itself says, the first that fits. */
  line?: string | { by: string; pick: Array<[words: string, line: string | null]> };
}

export interface FeedCard {
  /** What its readings are, in a word: "Power". */
  title: string;
  /** Not there: the feed's data does not age, or says itself when it is from. */
  old_after_minutes?: number;
  gone_after_minutes?: number;
  /** By path: "tanks[].level". */
  fields: Record<string, CardField>;
  lines: Record<string, Line>;
}

const TESTS: Record<Sign, (value: number, at: number) => boolean> = {
  "<": (value, at) => value < at,
  "<=": (value, at) => value <= at,
  ">": (value, at) => value > at,
  ">=": (value, at) => value >= at,
};
/** As server/providers/cards.py has them. */
const CHANGED: Record<string, (value: number) => number> = {
  "°C °F": (c) => (c * 9) / 5 + 32,
  "m/s mph": (v) => v * 2.237,
  "km/h mph": (v) => v * 0.6214,
};

/** A value in another unit, or null where the way there is not known. */
function converted(value: number, from: string | undefined, to: string | undefined): number | null {
  if (!to || from === to) return value;
  return CHANGED[`${from} ${to}`]?.(value) ?? null;
}

/** The level of a value given in the line's own unit. */
export function levelIn(line: Line | undefined, value: number): Level {
  if (!line) return "normal";
  const said = line.round ? Math.round(value) : value;
  for (let i = STEPS.length - 1; i >= 0; i--) {
    const step = line.steps[STEPS[i]];
    if (step && TESTS[step[0]](said, step[1])) return STEPS[i];
  }
  return "normal";
}

/** The line a reading is held against. `item`: the entry of a list it is in. */
export function lineOf(card: FeedCard | null | undefined, path: string, item?: object): Line | undefined {
  const line = card?.fields[path]?.line;
  if (!card || !line) return undefined;
  if (typeof line === "string") return card.lines[line];
  const said = String((item as Record<string, unknown> | undefined)?.[line.by] ?? "");
  const name = line.pick.find(([words]) => new RegExp(words, "i").test(said))?.[1];
  return name ? card.lines[name] : undefined;
}

/** The level of a reading as the feed has it. */
export function levelAt(card: FeedCard | null | undefined, path: string, value: number | null | undefined, item?: object): Level {
  const line = lineOf(card, path, item);
  if (!line || value == null) return "normal";
  const said = line.unit ? converted(value, card?.fields[path]?.unit, line.unit) : value;
  return said == null ? "normal" : levelIn(line, said);
}

/** A reading in the unit people read, as a whole number; null where there is none. */
export function shownAt(card: FeedCard | null | undefined, path: string, value: number | null | undefined): number | null {
  const field = card?.fields[path];
  if (!field?.unit || value == null || Number.isNaN(value)) return null;
  const said = converted(value, field.unit, field.shown);
  return said == null ? null : Math.round(said);
}

/** Where a line's crisis lies on a scale of 0 to 100, for a mark on the scale. */
export function crisisRange(line: Line | undefined): { from: number; to: number } | undefined {
  const crisis = line?.steps.crisis;
  if (!crisis) return undefined;
  return crisis[0].startsWith("<") ? { from: 0, to: crisis[1] } : { from: crisis[1], to: 100 };
}

/** After this long nothing in a reading is worth acting on, where no card says. */
const GONE_MINUTES = 24 * 60;

/** How old a feed's data may be, in minutes, and when it says nothing of now. A
 *  feed that came with no card (kept by a browser from before there were any)
 *  is given a day. */
export function agesOf(card: FeedCard | null | undefined): { old: number; gone: number } {
  return { old: card ? (card.old_after_minutes ?? Infinity) : GONE_MINUTES, gone: card?.gone_after_minutes ?? GONE_MINUTES };
}
