import { useCallback, useEffect, useRef, useState } from "react";

/** How long a picture that did not load is left out. */
const AGAIN_MS = 60_000;

/** The addresses that did not load, and the function that adds one. Each is tried again after a
 *  minute: without that, a short loss of the network empties a slideshow until the page is loaded anew. */
export function useBroken(): [ReadonlySet<string>, (url: string) => void] {
  const [broken, setBroken] = useState<ReadonlySet<string>>(new Set());
  const timers = useRef(new Set<number>());
  useEffect(() => {
    const running = timers.current;
    return () => running.forEach((timer) => window.clearTimeout(timer));
  }, []);
  const mark = useCallback((url: string) => {
    setBroken((old) => new Set(old).add(url));
    const timer = window.setTimeout(() => {
      timers.current.delete(timer);
      setBroken((old) => new Set([...old].filter((one) => one !== url)));
    }, AGAIN_MS);
    timers.current.add(timer);
  }, []);
  return [broken, mark];
}
