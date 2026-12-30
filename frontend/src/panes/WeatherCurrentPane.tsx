/**
 * Current weather — icon, temperature, condition, feels-like, UV badge.
 * Feed: weather (Tempest better_forecast shape: current_conditions uses
 * air_temperature / feels_like / conditions / icon, temps in °C).
 */

import { levelAt, shownAt, type FeedCard, type Level } from "../lib/feedCard";
import { useFeed, useFeedCard } from "../lib/useFeed";
import { weatherIcon } from "../lib/weather";

interface CurrentConditions {
  air_temperature?: number;
  feels_like?: number;
  conditions?: string;
  icon?: string;
  relative_humidity?: number;
  uv?: number;
  aqi?: number;
}

interface WeatherData {
  current_conditions?: CurrentConditions;
  location_name?: string;
}

/** A badge's colour for each level, those of the UV index: low, moderate, high,
 *  very high, extreme. */
const BADGE: Record<Level, string> = {
  normal: "var(--good)",
  concern: "#ffd166",
  warning: "var(--warn)",
  serious: "var(--bad)",
  crisis: "#b45cff",
};
/** The colour of a UV index, by the feed's line. */
export const uvColor = (card: FeedCard | null, uv: number) => BADGE[levelAt(card, "current_conditions.uv", uv)];

export function WeatherCurrentPane() {
  const weather = useFeed<WeatherData>("weather");
  const card = useFeedCard("weather");
  const current = weather?.current_conditions;

  if (!current) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for weather…</div>
      </div>
    );
  }

  const temp = shownAt(card, "current_conditions.air_temperature", current.air_temperature);
  const feels = shownAt(card, "current_conditions.feels_like", current.feels_like);

  return (
    <div className="pane weather-current-pane">
      <div className="wc-main">
        <span className="wc-icon">{weatherIcon(current.icon, current.conditions)}</span>
        <span className="wc-temp">{temp != null ? temp : "--"}°</span>
      </div>
      <div className="wc-condition">{current.conditions ?? ""}</div>
      <div className="wc-feels">
        {feels != null && <span>Feels like {feels}°</span>}
        {current.uv != null && (
          <span className="wc-badge" style={{ background: uvColor(card, current.uv) }}>
            UV {Math.round(current.uv)}
          </span>
        )}
        {current.aqi != null && (
          <span className="wc-badge" style={{ background: uvColor(card, current.aqi / 20) }}>
            AQI {Math.round(current.aqi)}
          </span>
        )}
      </div>
      <style>{`
        .weather-current-pane { align-items: center; justify-content: center; text-align: center; }
        .wc-main { display: flex; align-items: center; gap: 1.5vh; }
        .wc-icon { font-size: 6vh; }
        .wc-temp { font-size: 7vh; font-weight: 600; }
        .wc-condition { font-size: 2.4vh; margin-top: 0.5vh; }
        .wc-feels { font-size: 1.8vh; color: var(--text-secondary); margin-top: 0.8vh;
                    display: flex; align-items: center; gap: 1vh; }
        .wc-badge { font-size: 1.5vh; font-weight: 600; color: #16213e;
                    padding: 0.2vh 0.9vh; border-radius: 999px; }
      `}</style>
    </div>
  );
}
