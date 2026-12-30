import { useCallback, useEffect, useState } from "react";
import { makesIt, placeOf, postAsked, type AskedPlace, type AskedScreen } from "./askedScreen";
import { useFeed } from "./useFeed";

export interface AskedHere {
  asked: AskedScreen;
  /** What this display shows of it; null where it is another display's. */
  place: AskedPlace | null;
  /** Whether this page makes it. */
  makes: boolean;
  /** Ends it, on every display. */
  end: () => void;
}

/** The screen that was asked for, while there is one; it goes by this
 *  display's own clock too, so also when the server is gone. */
export function useAskedScreen(display: number): AskedHere | null {
  const asked = useFeed<AskedScreen>("asked-screen");
  const [ended, setEnded] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now);
  const until = asked?.until;
  useEffect(() => {
    if (until === undefined) return;
    setNow(Date.now());
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, until - Date.now()) + 20);
    return () => window.clearTimeout(timer);
  }, [until]);
  const id = asked?.id;
  const end = useCallback(() => {
    if (!id) return;
    setEnded(id);
    void postAsked("", { id }).catch(() => {}); // its time ends it at the latest
  }, [id]);

  if (!asked || asked.id === ended) return null;
  const [place, makes] = [placeOf(asked, display, now), makesIt(asked, display, now)];
  return place || makes ? { asked, place, makes, end } : null;
}
