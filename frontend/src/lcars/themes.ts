/** Every colour theme the LCARS screen can draw, in a file without its
 *  stylesheets, for what is loaded before any such screen is. "amber",
 *  "ice" and "violet" are working names for three older looks; each has its
 *  own stylesheet. */
export const LCARS_THEMES = ["ziggy", "picard", "amber", "ice", "violet"] as const;
export type LcarsTheme = (typeof LCARS_THEMES)[number];
