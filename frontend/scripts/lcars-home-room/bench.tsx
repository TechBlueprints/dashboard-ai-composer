/**
 * One of the dashboard's own widgets (src/lcars/home) alone on a screen of
 * the size that gives it so many rows, so high, and so much width. Everything
 * it shows is made up here. measure.mjs drives it: window.bench(...) draws
 * and says what is wrong with what is drawn, by the kit's check of a screen.
 */
import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { ComposedScreen, benchSize, checkDrawn, ownWidget, readRules, type Screen, type ThemeRules } from "lcars-ai-composer";
import { feedStore } from "../../src/lib/feedStore";
import { nowDate } from "../../src/lcars/clock";
import { kitTheme, type LcarsTheme } from "../../src/lcars/kit";
import { SharedBoard } from "../../src/lcars/home/widgets";

const RULES: Record<string, () => Promise<{ default: unknown }>> = {
  ziggy: () => import("lcars-ai-composer/themes/ziggy.rules.json"),
  slate: () => import("lcars-ai-composer/themes/slate.rules.json"),
  amber: () => import("lcars-ai-composer/themes/amber.rules.json"),
  ice: () => import("lcars-ai-composer/themes/ice.rules.json"),
  violet: () => import("lcars-ai-composer/themes/violet.rules.json"),
};

// ---- made-up feeds: as they usually are, and as long as they get ----
const picture = (hue: number, w = 400, h = 300) => `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="100%" height="100%" fill="hsl(${hue} 40% 45%)"/></svg>`)}`;
const SHORT = ["Tide Pool", "Glass Works", "Old Mill Weir", "Lantern Hill", "Boat House", "Fern Walk"];
const LONG = ["Upper Lantern Hill Botanical Conservatory", "Museum of Ropes, Sails and Signal Flags", "Old Mill Weir Picnic Ground and Boat Ramp"];
const KINDS = ["restaurant", "outdoor", "kids", "museum", "unique", "memory"];
function feeds(long: boolean) {
  const names = long ? LONG : SHORT;
  const place = (i: number) => ({
    name: names[i % names.length] + (i >= names.length ? ` ${i}` : ""), category: KINDS[i % KINDS.length], lat: 10 + 0.05 * Math.sin(i), lon: 20 + 0.08 * Math.cos(i * 1.7),
    drive_time: long ? 125 : 5 + i, distance: `${2 + i} mi`, photo_url: picture(i * 47, i % 3 ? 400 : 300, i % 3 ? 300 : 400), photo_source: long ? "Meadow Library" : "Ada", is_memory: KINDS[i % KINDS.length] === "memory",
  });
  const now = nowDate();
  const midnight = (d: number) => Math.floor(new Date(now.getFullYear(), now.getMonth(), now.getDate() + d).getTime() / 1000);
  const day = (d: number) => ({
    air_temp_high: long ? -12 : 21, air_temp_low: long ? -28 : 9, conditions: long ? "Thunderstorms likely" : "Clear", icon: long ? "possibly-thunderstorm-day" : "clear-day", uv_index_max: 11, precip_probability: 100,
    day_num: new Date(midnight(d) * 1000).getDate(), day_start_local: midnight(d), sunrise: midnight(d) + 6.5 * 3600, sunset: midnight(d) + 19.5 * 3600,
  });
  const hours = [0, 1, 2, 3, 4].flatMap((d) => Array.from({ length: 24 }, (_, h) => ({ air_temperature: long ? -21 : 14, local_day: day(d).day_num, local_hour: h, uv: 3, icon: day(d).icon, conditions: day(d).conditions })));
  const booking = (i: number) => ({
    name: names[i % names.length], type: i % 2 ? "dining" : "event", confirmed: true, place: long ? "Harbour Side" : "Pier 3", party: 2,
    time: `${String(8 + Math.floor(i * 1.5)).padStart(2, "0")}:${i % 2 ? "30" : "00"}`, end: `${String(9 + Math.floor(i * 1.5)).padStart(2, "0")}:00`, ...(long && i === 5 ? { warning: "Needs booking" } : {}),
  });
  return {
    activities: { location_name: long ? "Lantern Hill and the Lower Weirs" : "Lantern Hill", activities: Array.from({ length: 14 }, (_, i) => place(i)) },
    "area-photos": { location_name: long ? "Lantern Hill and the Lower Weirs" : "Lantern Hill", photos: Array.from({ length: 24 }, (_, i) => ({ ...place(i + 20), category: "memory", is_memory: true })) },
    "tv-input": { connected: true, current: "elsewhere", confirmed: true },
    gps: { latitude: 10, longitude: 20 },
    weather: {
      location_name: "Lantern Hill",
      current_conditions: { air_temperature: long ? -23 : 18, feels_like: long ? -31 : 17, conditions: day(0).conditions, icon: day(0).icon, relative_humidity: 100, uv: 11, wind_avg: long ? 14 : 3, wind_gust: long ? 27 : 5, wind_direction_cardinal: "WNW", sea_level_pressure: 1016, pressure_trend: long ? "falling" : "steady", dew_point: long ? -26 : 9 },
      forecast: { daily: [0, 1, 2, 3, 4].map(day), hourly: hours },
    },
    itinerary: {
      date: "", trip_name: long ? "A Summer at the Lower Weirs" : "Spring Trip", as_of: now.toISOString(), status: "ok", total_days: 28,
      day: { number: 23, parks: [long ? "Lower Weirs Gardens" : "Weir Gardens"], park_hours: long ? "10:15 AM – 10:45 PM, Members 9:45 AM, Lantern Evening 12:15 AM" : "10 AM – 6 PM", park_reservation: true, items: Array.from({ length: long ? 9 : 4 }, (_, i) => booking(i)) },
    },
  };
}

/** The empty frame's width, the screen's edge and the gap between two frames, in units. */
const [BESIDE, PAD, GAP] = [10, 1.2, 2.2];
ownWidget("bench-beside", { frame: () => null, room: { rows: { least: 1, want: 1, most: 1 }, width: { least: 1, want: 1 } } });

type Case = { widget: string; data: Record<string, unknown>; rows: number; w: number; m: number; theme: LcarsTheme; long: boolean };
let show: (c: Case) => void = () => {};
function Bench() {
  const [c, set] = useState<Case>();
  useEffect(() => void (show = set), []);
  if (!c) return null;
  const size = sizeOf(c);
  // As it stands on a home screen, with an empty frame beside it: the pictures have the first
  // column and the title, and the board and the weather the clock
  const column = (id: string, widget: string, units: number) => ({ width: units, track: `${units}vh`, frames: [{ id, title: "", about: "load" as const, bands: [{ rows: c.rows, widgets: [{ widget, data: c.data }] }] }] });
  const columns = [column("bench", c.widget, size.w - 2 * PAD - GAP - BESIDE), column("beside", "bench-beside", BESIDE)];
  const leads = c.widget === "place-photo" || c.widget === "photo-board";
  const screen: Screen = { title: "Lantern Hill", clock: c.widget === "photo-board" || c.widget === "weather-days" ? "bench" : "beside", columns: leads ? columns : columns.reverse() };
  return (
    <div key={JSON.stringify(c)} className="dash-lcars cols-travel frames-spine" style={{ display: "contents" }}>
      <SharedBoard feeds={{ photos: "area-photos", places: "activities" }}>
        <ComposedScreen screen={screen} theme={kitTheme(c.theme)} scale={100 / size.h} size={size} clock={nowDate} />
      </SharedBoard>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<Bench />);

const sizeOf = ({ rows, w, m }: Case) => { const s = benchSize(rows, w, m); return { ...s, w: s.w + GAP + BESIDE }; };
/** The window a case needs, at ten and a bit pixels a unit, as a display 1080 high has. */
export const windowFor = (c: Case) => { const s = sizeOf(c); return [Math.round(s.w * 10.8), Math.round(s.h * 10.8)]; };
const settled = (ms: number) => new Promise((r) => setTimeout(r, ms));
Object.assign(window, {
  windowFor,
  bench: async (c: Case) => {
    for (const [feed, data] of Object.entries(feeds(c.long))) feedStore.set({ feed, version: `${c.long}`, updated: new Date().toISOString(), source: {}, data });
    show(c);
    await document.fonts.ready;
    await settled(350);
    // Bars grow and words type themselves in: only what is there in the end counts
    for (const a of document.getAnimations()) if (Number.isFinite(a.effect?.getComputedTiming().endTime)) a.finish();
    await settled(100);
    const rules = readRules((await RULES[kitTheme(c.theme)]()).default) as ThemeRules;
    // A booking's notes show whole or not at all, by the room there is
    const notes = [...document.querySelectorAll(".lc-notes > span")].map((e) => `"${e.textContent}"`);
    return checkDrawn(rules).found.filter((f) => f.widget !== "bench-beside" && !(f.rule === "cut" && notes.includes(f.what))).map((f) => `${f.rule}: ${f.what}`);
  },
});
