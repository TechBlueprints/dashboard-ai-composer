/**
 * Day/night theming — ported from the welcome.html night-mode logic.
 *
 * Night is 8pm-7am. The layout document's theme.nightMode controls behavior:
 * "auto" (time-based), "on", or "off". A `night` class on <html> drives CSS;
 * panes (e.g. the map's tile layer) can also read useNightMode().
 */

import { useEffect, useState } from "react";

export type NightMode = "auto" | "on" | "off";

const NIGHT_START_HOUR = 20; // 8pm
const NIGHT_END_HOUR = 7; // 7am

export function isNightTime(date: Date = new Date()): boolean {
  const hour = date.getHours();
  return hour >= NIGHT_START_HOUR || hour < NIGHT_END_HOUR;
}

export function resolveNight(mode: NightMode): boolean {
  if (mode === "on") return true;
  if (mode === "off") return false;
  return isNightTime();
}

export function useNightMode(mode: NightMode = "auto"): boolean {
  const [night, setNight] = useState(() => resolveNight(mode));

  useEffect(() => {
    const update = () => setNight(resolveNight(mode));
    update();
    const timer = window.setInterval(update, 60_000);
    return () => clearInterval(timer);
  }, [mode]);

  useEffect(() => {
    document.documentElement.classList.toggle("night", night);
  }, [night]);

  return night;
}
