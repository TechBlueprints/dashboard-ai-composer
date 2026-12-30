/**
 * A crisis by the rules ("alerts" feed, server/spool/alerts.py) shows on
 * whatever screen stands. A home screen shows it in the frame it is about; a
 * screen a model made may have no such frame, so the program puts one first.
 */

import type { Brief, BriefFrame } from "lcars-ai-composer";

export interface Alerts {
  panes?: Record<string, { message: string; severity: string }[]>;
}

/** The words of each crisis there is, once. */
export function crisesIn(alerts: Alerts | null | undefined): string[] {
  const all = Object.values(alerts?.panes ?? {}).flat();
  return [...new Set(all.filter((alert) => alert?.severity === "critical" && alert.message).map((alert) => alert.message))];
}

const frame = (words: string[]): BriefFrame => ({
  id: "crisis-by-rule",
  title: words.length > 1 ? "Alerts" : "Alert",
  about: "tell",
  matters: 1,
  widgets: [{ widget: "numbered-lines", data: { numbers: false, lines: words.map((text, n) => ({ id: `crisis-${n}`, text, state: "crisis" })) } }],
});

/** The brief with the crises before all else on it. */
export const withCrises = (brief: Brief, words: string[]): Brief => (words.length ? { ...brief, frames: [frame(words), ...brief.frames] } : brief);
