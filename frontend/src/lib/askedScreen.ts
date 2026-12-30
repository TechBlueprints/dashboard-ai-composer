/**
 * A screen that somebody asked for in a sentence ("asked-screen" feed,
 * server/providers/asked_screen.py): what this display has of it, and the way
 * to end it. The server lists the feed only where a deployment turns this on,
 * and it is empty while no screen is asked for.
 */

export interface AskedPlace {
  kind: "working" | "failed" | "composed" | "saved";
  /** A saved one: the layout state of that name. */
  screen?: string;
}

export interface AskedScreen {
  id: string;
  state: "working" | "standing" | "failed";
  /** What is being done: "compose" and "look" are a page's part. */
  step: "route" | "compose" | "look" | "done";
  sentence: string;
  by?: string | null;
  /** In ms since 1970: nothing of it is drawn after this, whatever the server says. */
  until: number;
  /** By a display's number, or "all". */
  displays: Record<string, AskedPlace>;
  /** Of a composed one: the kit's brief, and the view its pointers go into. */
  brief?: { title: string; frames: unknown[] };
  feeds?: Record<string, unknown>;
  /** What each field in the view is, for the model. */
  notes?: string;
  /** Why there is none. */
  says?: string;
}

/** What a display shows of it now, if anything. */
export function placeOf(asked: AskedScreen | null | undefined, display: number, now: number): AskedPlace | null {
  if (!asked || !(now < asked.until)) return null;
  return asked.displays[String(display)] ?? asked.displays.all ?? null;
}

/** Whether a new screen is made by this display's page: the first display's,
 *  or that of the only one it is for. */
export function makesIt(asked: AskedScreen | null | undefined, display: number, now: number): boolean {
  if (!asked || !(now < asked.until) || (asked.step !== "compose" && asked.step !== "look")) return false;
  return (Number(Object.keys(asked.displays)[0]) || 1) === display;
}

/** The server refused, and why. `gone`: there is no such screen any more. */
export class Refused extends Error {
  gone: boolean;
  constructor(message: string, gone: boolean) {
    super(message);
    this.gone = gone;
  }
}

export async function postAsked(path: "" | "/job" | "/model", body: Record<string, unknown>, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/screen${path}`, {
    method: "POST",
    headers: { "X-Dashboard-Action": "screen", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const said = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok) throw new Refused(String(said.error ?? response.status), response.status === 410 || response.status === 404);
  return said;
}
