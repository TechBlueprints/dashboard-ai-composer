/**
 * Deterministic layout packer — turns editorial choices into rectangles.
 *
 * The layout document (layout/v2) only says WHICH panes appear and how
 * important they are; this packer computes the geometry, so gaps and
 * overlaps are impossible by construction.
 *
 * Recursive binary space partition: the heaviest item takes a slice of the
 * current rectangle sized by weight (clamped to the item's min/max screen
 * fraction and to what the remaining items' minimums still allow); the rest
 * recurse into the remainder. The split direction follows the rectangle's
 * longer physical axis, overridden when an item's aspect requires or
 * prefers the other cut.
 */

export type Aspect =
  | "landscape"
  | "portrait"
  | "prefer-landscape"
  | "prefer-portrait"
  | "any";

export interface PackItem {
  key: string;
  weight: number;
  /** min/max screen-fraction (relative to the FULL viewport, like the catalog) */
  min: number;
  max: number;
  aspect: Aspect;
}

/** Fractions of the packing area (0..1). */
export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

function clamp(value: number, lo: number, hi: number): number {
  return Math.min(Math.max(value, lo), hi);
}

/** Physical aspect ratio (width/height in pixels) of a fractional rect. */
function physicalAspect(rect: Rect, vpW: number, vpH: number): number {
  const w = rect.w * vpW;
  const h = rect.h * vpH;
  return h > 0 ? w / h : 1;
}

/** How well a box shape satisfies an aspect preference (higher = better). */
function aspectScore(aspect: Aspect, boxAspect: number): number {
  switch (aspect) {
    case "landscape":
      return boxAspect >= 1 ? boxAspect : -100 + boxAspect; // hard requirement
    case "portrait":
      return boxAspect <= 1 ? 1 / boxAspect : -100 + 1 / boxAspect;
    case "prefer-landscape":
      return boxAspect >= 1 ? 1 : boxAspect;
    case "prefer-portrait":
      return boxAspect <= 1 ? 1 : 1 / boxAspect;
    default:
      // "any": mildly prefer non-extreme boxes
      return -Math.abs(Math.log(boxAspect));
  }
}

function slice(rect: Rect, frac: number, direction: "columns" | "rows"):
    { first: Rect; rest: Rect } {
  if (direction === "columns") {
    return {
      first: { x: rect.x, y: rect.y, w: rect.w * frac, h: rect.h },
      rest: { x: rect.x + rect.w * frac, y: rect.y, w: rect.w * (1 - frac), h: rect.h },
    };
  }
  return {
    first: { x: rect.x, y: rect.y, w: rect.w, h: rect.h * frac },
    rest: { x: rect.x, y: rect.y + rect.h * frac, w: rect.w, h: rect.h * (1 - frac) },
  };
}

/**
 * Pack items into the unit square. vpW/vpH are the physical pixel size of
 * the packing area (used only for aspect decisions). Returns a rect per key.
 *
 * force: "rows" stacks items top-to-bottom in document order; "columns"
 * places them left-to-right — used by groups with an explicit direction.
 */
export function pack(
  items: PackItem[],
  vpW: number,
  vpH: number,
  force?: "columns" | "rows",
): Map<string, Rect> {
  const result = new Map<string, Rect>();
  if (!items.length) return result;
  // Forced direction keeps document order (the layout author's stacking
  // order); free packing sorts by weight so heavy panes claim space first.
  const ordered = force
    ? [...items]
    : [...items].sort((a, b) => b.weight - a.weight);
  packInto(ordered, { x: 0, y: 0, w: 1, h: 1 }, vpW, vpH, result, force);
  return result;
}

function packInto(
  items: PackItem[],
  rect: Rect,
  vpW: number,
  vpH: number,
  result: Map<string, Rect>,
  force?: "columns" | "rows",
): void {
  const [first, ...rest] = items;
  if (!first) return;

  if (!rest.length) {
    result.set(first.key, rect);
    return;
  }

  const rectArea = rect.w * rect.h;
  if (rectArea <= 0) {
    // Degenerate — everything collapses; assign zero rects defensively
    for (const item of items) result.set(item.key, { ...rect, w: 0, h: 0 });
    return;
  }

  const totalWeight = items.reduce((sum, item) => sum + item.weight, 0);
  const restMins = rest.reduce((sum, item) => sum + item.min, 0);

  // Fraction of THIS rect the first item takes
  let frac = clamp(
    first.weight / totalWeight,
    first.min / rectArea,
    first.max / rectArea,
  );
  // Leave room for the rest's minimums (with a little slack)
  const maxAllowed = 1 - restMins / rectArea;
  frac = clamp(frac, 0.1, Math.max(0.1, Math.min(0.9, maxAllowed)));

  // Pick the split direction that best serves the first item's aspect;
  // break ties toward cutting the longer physical axis. An explicit forced
  // direction (group "direction") overrides.
  const byColumns = slice(rect, frac, "columns");
  const byRows = slice(rect, frac, "rows");

  let chosen: { first: Rect; rest: Rect };
  if (force) {
    chosen = force === "columns" ? byColumns : byRows;
  } else {
    const scoreColumns =
      aspectScore(first.aspect, physicalAspect(byColumns.first, vpW, vpH));
    const scoreRows =
      aspectScore(first.aspect, physicalAspect(byRows.first, vpW, vpH));
    if (Math.abs(scoreColumns - scoreRows) > 1e-9) {
      chosen = scoreColumns > scoreRows ? byColumns : byRows;
    } else {
      chosen = physicalAspect(rect, vpW, vpH) >= 1 ? byColumns : byRows;
    }
  }

  result.set(first.key, chosen.first);
  packInto(rest, chosen.rest, vpW, vpH, result, force);
}
