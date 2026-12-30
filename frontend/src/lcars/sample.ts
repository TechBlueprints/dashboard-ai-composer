/**
 * Sample feeds for the LCARS mock-up, used only when a feed has no live
 * or cached data (the kiosk is off or out of reach). The frames say so in
 * their bottom bars. The readings are a travel trailer's in winter; the place
 * is made up, and so are the hours its sun rises and sets.
 *
 * Their cards are the server's own, written out by
 * server/scripts/sample_cards.py; a server test fails when they are out of date.
 *
 * Kept out of the feed store on purpose: the store mirrors what it holds
 * to localStorage, and sample data must never look like a cached feed.
 */

import { createContext, useContext } from "react";
import type { FeedCard } from "../lib/feedCard";
import { useFeedEnvelope } from "../lib/useFeed";
import cards from "./sample-cards.json";

/** True under the mock-up harness: a missing feed falls back to a sample. */
export const LcarsSampleContext = createContext(false);

const SAMPLES: Record<string, unknown> = {
  victron: {
    batteries: [
      { name: "Battery RS", soc: 99, voltage: 13.59, current: 0, temperature: 22.8 },
      { name: "Battery CS", soc: 99, voltage: 13.62, current: 0, temperature: 23.2 },
      { name: "Shunt Curb Side", soc: 99.1, voltage: 13.6, current: 1.2, temperature: 17 },
      { name: "Shunt Road Side", soc: 100, voltage: 13.61, current: 0.9, temperature: 17 },
    ],
    battery_aggregate: { soc: 82.7, current: 0 },
    tanks: [
      { name: "Propane CS", level: 100, type: "LPG" },
      { name: "Propane RS", level: 100, type: "LPG" },
      { name: "Fresh Water", level: 0, type: "Fresh water" },
      { name: "Toilet Water", level: 0, type: "Black water (sewage)" },
      { name: "Wash Water", level: 19, type: "Waste water" },
      { name: "Propane Stl2", level: 0, type: "LPG" },
    ],
    temperatures: [
      { name: "Airstream Cabin", temperature: 8.5 },
      { name: "Outdoor", temperature: 8.3 },
      { name: "Electrical Bay", temperature: 17.1 },
      { name: "Freezer", temperature: 10 },
      { name: "Bedroom", temperature: 7.8 },
      { name: "Fridge", temperature: 10.1 },
      { name: "Tech Cabinet", temperature: 11.5 },
      { name: "AC Rear", temperature: 9.4 },
    ],
    multiplus: {
      ac_in_l1: 335,
      ac_in_l2: 2,
      ac_out_l1: 36,
      ac_out_l2: 2,
      charge_state: "Absorption",
      dc_power: 287.2,
      current_limit: 50,
      on_shore: true,
    },
    solar: [
      { name: "EXTERIOR", power: 0, max_watts: 800 },
      { name: "", power: 0, max_watts: 800 },
      { name: "ROOFTOP SOLAR", power: 0, max_watts: 800 },
    ],
    dcdc: [
      { name: "24v Front Bay", state: "Power Supply Mode" },
      { name: "24v Mid Bay", state: "Power Supply Mode" },
      { name: "48v Mid Bay", state: "Power Supply Mode" },
      { name: "48v Front Bay", state: "Power Supply Mode" },
    ],
    dc_system: 258.4,
    system_state: "idle",
    alternator: { name: "Truck Connection", output_current: 0, output_voltage: 13.57, state: "Off" },
  },
  weather: {
    location_name: "Example Station",
    current_conditions: {
      air_temperature: 4,
      feels_like: 0,
      conditions: "Rain Possible",
      relative_humidity: 74,
      uv: 0,
      wind_avg: 5,
      wind_gust: 5,
      wind_direction_cardinal: "ESE",
      sea_level_pressure: 1007.9,
      pressure_trend: "steady",
      dew_point: 0,
    },
    forecast: {
      daily: [
        { day_num: 4, day_start_local: 1796360400, conditions: "Rain Likely", air_temp_high: 4, air_temp_low: -2, precip_probability: 50, sunrise: 1796386200, sunset: 1796418600 },
        { day_num: 5, day_start_local: 1796446800, conditions: "Snow Likely", air_temp_high: 4, air_temp_low: 1, precip_probability: 80, sunrise: 1796472600, sunset: 1796505000 },
        { day_num: 6, day_start_local: 1796533200, conditions: "Snow Possible", air_temp_high: 4, air_temp_low: -2, precip_probability: 20, sunrise: 1796559000, sunset: 1796591400 },
      ],
      hourly: [
        { local_day: 4, local_hour: 21, air_temperature: 4, uv: 0 },
        { local_day: 5, local_hour: 8, air_temperature: 1, uv: 0 },
        { local_day: 5, local_hour: 12, air_temperature: 2, uv: 1 },
        { local_day: 5, local_hour: 17, air_temperature: 4, uv: 0 },
        { local_day: 5, local_hour: 21, air_temperature: 1, uv: 0 },
        { local_day: 6, local_hour: 8, air_temperature: -2, uv: 0 },
        { local_day: 6, local_hour: 12, air_temperature: 3, uv: 1 },
        { local_day: 6, local_hour: 17, air_temperature: 3, uv: 0 },
        { local_day: 6, local_hour: 21, air_temperature: -2, uv: 0 },
      ],
    },
  },
};

/** A feed for an LCARS pane: live or cached data, else the sample under
 *  the mock-up harness. `sample` is true when the sample is what you got.
 *  `card` has the units and lines of its readings (lib/feedCard.ts). */
export function useLcarsFeed<T>(feed: string): { data: T | null; card: FeedCard | null; sample: boolean } {
  const live = useFeedEnvelope<T>(feed);
  const allowSample = useContext(LcarsSampleContext);
  if (live?.data != null) return { data: live.data, card: live.card ?? null, sample: false };
  const fallback = allowSample ? ((SAMPLES[feed] as T | undefined) ?? null) : null;
  const card = fallback != null ? ((cards as unknown as Record<string, FeedCard>)[feed] ?? null) : null;
  return { data: fallback, card, sample: fallback != null };
}
