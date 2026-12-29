/**
 * Current weather — icon, temperature, condition, feels-like, UV badge.
 * Feed: weather (Tempest better_forecast shape: current_conditions uses
 * air_temperature / feels_like / conditions / icon, temps in °C).
 */

import { useFeed } from "../lib/useFeed";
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

/** Feed temps are °C; the dashboard displays °F (legacy behavior). */
export function cToF(c?: number | null): number | null {
  if (c == null || Number.isNaN(c)) return null;
  return Math.round((c * 9) / 5 + 32);
}

/** UV index → badge color (legacy uv-low/…/uv-extreme classes). */
export function uvColor(uv: number): string {
  if (uv <= 2) return "var(--good)";
  if (uv <= 5) return "#ffd166";
  if (uv <= 7) return "var(--warn)";
  if (uv <= 10) return "var(--bad)";
  return "#b45cff";
}

export function WeatherCurrentPane() {
  const weather = useFeed<WeatherData>("weather");
  const current = weather?.current_conditions;

  if (!current) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for weather…</div>
      </div>
    );
  }

  const temp = cToF(current.air_temperature);
  const feels = cToF(current.feels_like);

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
          <span className="wc-badge" style={{ background: uvColor(current.uv) }}>
            UV {Math.round(current.uv)}
          </span>
        )}
        {current.aqi != null && (
          <span className="wc-badge" style={{ background: uvColor(current.aqi / 20) }}>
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
