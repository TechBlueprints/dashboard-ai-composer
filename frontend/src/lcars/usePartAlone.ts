/**
 * One part of a screen shown alone, with the room of its whole column: a
 * touch asks for it (`View`), and `Close` puts the screen back, as does a
 * minute without a touch. As a part opened on a made-up screen of the kit
 * does.
 */

import { useCallback, useEffect, useState } from "react";

/** A touch is seen to land before the part opens. */
const OPENS_AFTER_MS = 250;
const CLOSES_AFTER_MS = 60_000;

export function usePartAlone() {
  const [alone, setAlone] = useState<string>();
  useEffect(() => {
    if (alone === undefined) return;
    let timer = window.setTimeout(() => setAlone(undefined), CLOSES_AFTER_MS);
    const touched = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setAlone(undefined), CLOSES_AFTER_MS);
    };
    window.addEventListener("pointerdown", touched);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("pointerdown", touched);
    };
  }, [alone]);
  const onOpen = useCallback((part: string) => void window.setTimeout(() => setAlone(part), OPENS_AFTER_MS), []);
  const onClose = useCallback(() => setAlone(undefined), []);
  return { alone, onOpen, onClose };
}
