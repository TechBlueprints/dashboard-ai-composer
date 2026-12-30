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
import CARDS from "../../src/lcars/sample-cards.json";
import type { FeedCard } from "../../src/lib/feedCard";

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
    gps: { latitude: 10.25, longitude: 20, speed_mph: long ? 188 : 7, source: long ? "ip-geolocation" : "manual" },
    motion: { speed_mph: 7 },
    "nearby-place": { place: { name: names[0] }, lat: 11, lon: 20 },
    peplink: router(long),
    "llm-status": { state: long ? "unreachable" : "ok" },
    victron: power(long),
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

/** A trailer's readings: with every one there is and the longest words, or few and small. */
function power(long: boolean) {
  const pick = <T,>(all: T[], few: number) => all.slice(0, long ? all.length : few);
  return {
    batteries: pick(["Battery Fore", "Battery Aft", "Battery Mid", "Battery Spare"], 2).map((name) => ({ name, soc: long ? 100 : 64, voltage: long ? 13.88 : 13.2 })),
    battery_aggregate: { soc: 64, current: long ? -188.8 : 4.4 },
    tanks: pick([["Propane Left", "LPG"], ["Fresh Water", "Fresh water"], ["Wash Water", "Waste water"], ["Propane Right", "LPG"], ["Propane Spare", "LPG"], ["Toilet Water", "Black water (sewage)"]], 3).map(([name, type]) => ({ name, type, level: long ? 100 : 50 })),
    temperatures: ["Cabin", "Bedroom", "Outdoor", "Fridge", "Freezer", "Electrical", "Tech", "AC Rear"].map((name) => ({ name, temperature: long ? 43 : 12 })),
    multiplus: { ac_in_l1: long ? 5888 : 0, ac_out_l1: long ? 5888 : 90, dc_power: long ? 2888 : -90, charge_state: long ? "Absorption" : "Inverting", current_limit: 50, on_shore: long },
    solar: [{ name: "Roof", power: long ? 1188 : 40, max_watts: 1200 }],
    dcdc: pick(["One", "Two", "Three"], 1).map((name) => ({ name, state: "On" })),
    dc_system: long ? 1888 : 60,
    alternator: { output_power: long ? 1188 : 0 },
  };
}
/** A router's links: as many as fill a list, or two. */
function router(long: boolean) {
  const link = (name: string, statusLed: string, message: string, level?: number) => ({ name, enable: true, statusLed, message, ...(level == null ? {} : { type: "cellular", cellular: { signalLevel: level } }) });
  const wan = [link("Dish", "green", "Connected"), link("Cellular 1", "yellow", "Standby", 4), ...(long ? [link("Cellular 2", "yellow", "Standby", 2), link("Wi-Fi WAN on 5 GHz", "red", "No Available Network")] : [])];
  return { wan: { ...Object.fromEntries(wan.map((w, i) => [i + 1, w])), order: wan.map((_, i) => i + 1) }, speedfusion: { status: long ? "CREATING_TUNNEL" : "CONNECTED", name: "Home" }, clients: long ? 118 : 3 };
}

/** The empty frame's width, the screen's edge and the gap between two frames, in units. */
const [BESIDE, PAD, GAP] = [10, 1.2, 2.2];
ownWidget("bench-beside", { frame: () => null, room: { rows: { least: 1, want: 1, most: 1 }, width: { least: 1, want: 1 } } });

/** What may stand in the first column with the screen's title, and what may have the clock. */
const LEADS = ["place-photo", "photo-board", "power-stores", "power-pair-stores"];
const CLOCKED = ["photo-board", "weather-days", "weather-now", "here-map", "power-stores", "motion-speed"];

type Case = { widget: string; data: Record<string, unknown>; rows: number; w: number; m: number; theme: LcarsTheme; long: boolean };
let show: (c: Case) => void = () => {};
function Bench() {
  const [c, set] = useState<Case>();
  useEffect(() => void (show = set), []);
  if (!c) return null;
  const size = sizeOf(c);
  // As it stands on a home screen, with an empty frame beside it
  const column = (id: string, widget: string, units: number) => ({ width: units, track: `${units}vh`, frames: [{ id, title: "", about: "load" as const, bands: [{ rows: c.rows, widgets: [{ widget, data: c.data }] }] }] });
  const columns = [column("bench", c.widget, size.w - 2 * PAD - GAP - BESIDE), column("beside", "bench-beside", BESIDE)];
  const leads = LEADS.includes(c.widget);
  const screen: Screen = { title: "Lantern Hill", clock: CLOCKED.includes(c.widget) ? "bench" : "beside", columns: leads ? columns : columns.reverse() };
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
    for (const [feed, data] of Object.entries(feeds(c.long))) {
      // With its card where the page has one for its samples: units and lines come with the feed
      const card = (CARDS as unknown as Record<string, FeedCard>)[feed];
      feedStore.set({ feed, version: `${c.long}`, updated: new Date().toISOString(), source: {}, data, ...(card ? { card } : {}) });
    }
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
