/**
 * Makes the screen that was asked for (compose.ts), and draws each answer to
 * have it checked: at its true size, but under everything else on the display.
 * The check reads the laid-out page, so what lies over it does not matter;
 * it must not be hidden, or the check would skip it.
 */

import { useEffect, useRef, useState } from "react";
import { checkDrawn, firstAnswer, secondLook, type Brief, type Drawn, type Guide } from "lcars-ai-composer";
import { postAsked } from "../../lib/askedScreen";
import type { LookAskedProps } from "../../looks";
import { themeRules } from "../kit";
import { askedTheme, BriefScreen, placed, usePlacing } from "./AskedScreen";
import { makeScreen } from "./compose";

const PAGE = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
/** Widgets that fit their words to their room do it over a few frames. */
const SETTLES_MS = 400;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
/** A frame, or a moment where the browser draws none (a page nobody sees). */
const drawnOnce = () => Promise.race([new Promise((r) => requestAnimationFrame(r)), wait(250)]);

const never = () => {};

export function AskedMaker({ asked, display, theme }: LookAskedProps) {
  const [draft, setDraft] = useState<{ brief: Brief; n: number } | null>(null);
  const layer = useRef<HTMLDivElement>(null);
  const placing = usePlacing(display);
  const colours = askedTheme(theme);
  // The making goes by what there was when it began; the size it is drawn at is always this moment's
  const [job] = useState(asked);
  const feeds = job.feeds ?? {};
  const latest = useRef({ placing, colours });
  latest.current = { placing, colours };

  useEffect(() => {
    const stop = new AbortController();
    let n = 0;
    const draw = async (brief: Brief): Promise<Drawn> => {
      setDraft({ brief, n: ++n });
      await drawnOnce();
      await document.fonts.ready;
      await drawnOnce();
      await wait(SETTLES_MS);
      const { screen } = placed(brief, feeds, latest.current.placing);
      const { words, found } = checkDrawn(await themeRules(latest.current.colours), layer.current?.querySelector(".lcars-screen") ?? null);
      return { screen, words, faults: found.map((f) => `${f.widget ? `${f.widget}, ` : ""}${f.rule}: ${f.what}`) };
    };
    const guide = () => import("lcars-ai-composer/guide/composer/guide.json").then((file) => file.default as unknown as Guide);
    // Not at once: React's strict mode mounts everything twice
    const begin = window.setTimeout(() => {
      void makeScreen({ job, page: PAGE, kit: { firstAnswer, secondLook }, guide, draw, post: postAsked, signal: stop.signal }).then(() => setDraft(null));
    });
    return () => {
      window.clearTimeout(begin);
      stop.abort();
    };
    // One making for each asked screen: App gives it its id as the key
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job]);

  if (!draft) return null;
  return (
    <div ref={layer} aria-hidden="true" style={{ position: "fixed", inset: 0, zIndex: -1, pointerEvents: "none" }}>
      <BriefScreen key={draft.n} brief={draft.brief} feeds={feeds} placing={placing} theme={colours} onClose={display === 1 ? never : undefined} />
    </div>
  );
}
