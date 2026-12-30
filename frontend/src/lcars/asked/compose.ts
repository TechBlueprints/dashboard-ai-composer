/**
 * The making of a screen that was asked for, in the page of a display it is
 * for: the kit's two steps (firstAnswer, secondLook), with the server between
 * them and the model. The page is where a drawing can be looked at, at the size
 * it will have. Nothing is drawn here: `draw` is AskedMaker.tsx's, and the
 * kit's steps are handed in, so that a test needs neither.
 */

import type { Ask, Brief, Drawn, firstAnswer, Guide, secondLook } from "lcars-ai-composer";
import { Refused, type AskedScreen, type postAsked } from "../../lib/askedScreen.ts";

export interface Making {
  job: Pick<AskedScreen, "id" | "sentence" | "feeds" | "notes">;
  /** This page's own name: the server lets one page make a screen. */
  page: string;
  kit: { firstAnswer: typeof firstAnswer; secondLook: typeof secondLook };
  guide: () => Promise<Guide>;
  draw: (brief: Brief) => Promise<Drawn>;
  post: typeof postAsked;
  signal: AbortSignal;
  /** Between two tries when the server cannot be reached. */
  pause?: number;
}

/** What each field is comes before the kit's own text, which has no place for it. */
const WHAT_IT_MEANS = "What the data's fields are, with their units and the lines past which something is in trouble:";

/** Whether this page made it (or tried). */
export async function makeScreen({ job, page, kit, guide: load, draw, post, signal, pause = 1000 }: Making): Promise<boolean> {
  const { id } = job;
  const tell = (body: Record<string, unknown>) => post("/job", { id, page, ...body }, signal);
  const ask: Ask = async ({ kind, system, user, turns, schema }) => {
    const words = job.notes ? `${WHAT_IT_MEANS}\n\n${job.notes}\n\n${user}` : user;
    const { number } = await post("/model", { id, page, kind, system, user: words, turns, schema }, signal);
    for (;;) {
      let said: Record<string, unknown>;
      try {
        said = await post("/model", { id, page, number }, signal);
      } catch (error) {
        if (error instanceof Refused || signal.aborted) throw error;
        await new Promise((r) => setTimeout(r, pause)); // the answer is kept there until it is fetched
        continue;
      }
      if (!said.done) continue;
      if (typeof said.text !== "string") throw new Error("the model gave no answer");
      return said.text;
    }
  };

  try {
    if ((await tell({ claim: true })).yours !== true) return false;
    const guide = await load();
    const request = { ask: job.sentence, feeds: job.feeds ?? {} };
    const first = await kit.firstAnswer({ guide, request, ask });
    if (!first.brief || first.wrong.length) throw new Error(`the program cannot use the model's answer: ${first.wrong.slice(0, 3).join("; ") || "no JSON"}`);
    const about = (drawn: Drawn) => ({ title: drawn.screen.title, frames: drawn.screen.columns.flatMap((column) => column.frames.map((frame) => frame.title)), faults: drawn.faults });
    const one = await draw(first.brief);
    await tell({ first: { brief: first.brief, report: { ...about(one), calls: first.calls, sent_back: first.sentBack, widgets: first.only, parts: first.parts } } });

    let last = one;
    const looked = await kit.secondLook({ guide, request, first, ask, draw: async (brief) => (last = brief === first.brief ? one : await draw(brief)) });
    const { brief, took, why, missing, unmarked, extra, calls } = looked;
    await tell({ look: { brief: took === "second" ? brief : null, report: { took, why, missing, unmarked, extra, calls, ...about(took === "second" ? last : one) } } });
  } catch (error) {
    if (signal.aborted || (error instanceof Refused && error.gone)) return true; // somebody ended it
    await tell({ failed: error instanceof Error ? error.message : String(error) }).catch(() => {});
  }
  return true;
}
