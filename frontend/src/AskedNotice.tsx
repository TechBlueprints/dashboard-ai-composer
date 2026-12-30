/**
 * What the displays say while a screen that somebody asked for is being made,
 * and for a moment when none came (lib/askedScreen.ts): in the frame a message
 * has, over the home screen, which goes on under it. On the touchscreen
 * its button ends the making.
 */

import { Suspense } from "react";
import type { AskedHere } from "./lib/useAskedScreen";
import { messageFrame } from "./ScreenMessage";

const BEING_MADE = "A screen is being made";
const NEVER_CAME = "No screen came";

export function AskedNotice({ here: { asked, end }, display, look, theme }: { here: AskedHere; display: number; look?: string; theme?: string }) {
  const { Frame, colours } = messageFrame(look, theme);
  const made = asked.state === "working";
  const text = made ? BEING_MADE : (asked.says ?? NEVER_CAME);
  return (
    <div className="message-over" role="status" aria-label={text} onPointerDown={(e) => e.stopPropagation()} onTouchStart={(e) => e.stopPropagation()}>
      <Suspense fallback={null}>
        <Frame id={`${asked.id}-${asked.state}`} data={{ text, state: made ? "growing" : "done" }} display={display} sender={asked.by ?? undefined} theme={colours} onDismiss={display === 1 ? end : undefined} />
      </Suspense>
    </div>
  );
}
