/**
 * Forecast — 3-day grid ported from welcome.html's .forecast-grid.
 * Header row of days, Hi/Lo row with icon and peak-UV badge, then
 * Morning / Noon / Evening / Night rows filled from the hourly forecast
 * (matched on local_day + local_hour; past hours estimated from daily
 * hi/lo like the legacy dashboard).
 * Feed: weather.
 */

import { Fragment, useEffect, useState } from "react";

import { shownAt } from "../lib/feedCard";
import { useFeed, useFeedCard } from "../lib/useFeed";
import {
  dayLabel,
  daysAhead,
  estimateTemp,
  hourOf,
  peakUv,
  weatherIcon,
  type ForecastDay,
  type ForecastHour,
} from "../lib/weather";
import { uvColor } from "./WeatherCurrentPane";

interface WeatherData {
  forecast?: {
    daily?: ForecastDay[];
    hourly?: ForecastHour[];
  };
}

const PERIODS: { label: string; hour: number }[] = [
  { label: "Morn", hour: 8 },
  { label: "Noon", hour: 12 },
  { label: "Eve", hour: 17 },
  { label: "Night", hour: 21 },
];

export function ForecastPane() {
  const weather = useFeed<WeatherData>("weather");
  const card = useFeedCard("weather");
  // The days move on at midnight, whether or not there is a new forecast
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 20_000);
    return () => window.clearInterval(timer);
  }, []);
  const daily = daysAhead(weather?.forecast?.daily ?? [], now);
  const hourly = weather?.forecast?.hourly ?? [];

  if (daily.length === 0) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for forecast…</div>
      </div>
    );
  }

  return (
    <div className="pane forecast-pane">
      <div className="pane-title">3-Day Forecast</div>
      <div className="fc-grid" style={{ gridTemplateColumns: `auto repeat(${daily.length}, 1fr)` }}>
        <div />
        {daily.map((day, i) => (
          <div className="fc-header" key={`h${i}`}>
            {dayLabel(day, i, now)}
          </div>
        ))}

        <div className="fc-label">Hi / Lo</div>
        {daily.map((day, i) => {
          const hi = shownAt(card, "forecast.daily[].air_temp_high", day.air_temp_high);
          const lo = shownAt(card, "forecast.daily[].air_temp_low", day.air_temp_low);
          const uv = peakUv(hourly, day);
          return (
            <div className="fc-cell fc-hilo" key={`d${i}`}>
              <span className="fc-icon">{weatherIcon(day.icon, day.conditions)}</span>
              <span>
                <span className="fc-hi">{hi != null ? hi : "--"}°</span>
                <span className="fc-lo">/{lo != null ? lo : "--"}°</span>
              </span>
              <span className="fc-badges">
                <span className="fc-badge" style={{ background: uvColor(card, uv) }}>
                  UV {uv}
                </span>
                {(day.precip_probability ?? 0) > 0 && (
                  <span className="fc-badge fc-precip">💧 {day.precip_probability}%</span>
                )}
              </span>
            </div>
          );
        })}

        {PERIODS.map((period) => (
          <Fragment key={period.label}>
            <div className="fc-label">{period.label}</div>
            {daily.map((day, i) => {
              const h = hourOf(hourly, day, period.hour);
              const temp = shownAt(card, "forecast.hourly[].air_temperature", h ? h.air_temperature : estimateTemp(day, period.hour));
              const icon = h
                ? weatherIcon(h.icon, h.conditions)
                : weatherIcon(day.icon, day.conditions);
              return (
                <div className="fc-cell" key={`${period.label}${i}`}>
                  <span className="fc-icon">{icon}</span>
                  <span className="fc-temp">{temp != null ? temp : "--"}°</span>
                </div>
              );
            })}
          </Fragment>
        ))}
      </div>
      <style>{`
        .forecast-pane { }
        .fc-grid { flex: 1; display: grid; grid-template-columns: auto repeat(3, 1fr);
                   grid-auto-rows: minmax(0, auto); align-items: center;
                   gap: 0.6vh 1vh; min-height: 0; overflow: hidden; }
        .fc-header { text-align: center; font-size: 1.9vh; font-weight: 600;
                     color: var(--accent); text-transform: uppercase;
                     letter-spacing: 0.1em; }
        .fc-label { font-size: 1.6vh; color: var(--text-secondary); white-space: nowrap; }
        .fc-cell { display: flex; align-items: center; justify-content: center;
                   gap: 0.8vh; font-size: 2vh; }
        .fc-hilo { flex-direction: column; gap: 0.2vh;
                   background: var(--panel-bg); border: 1px solid var(--panel-border);
                   border-radius: calc(var(--radius) - 4px); padding: 0.7vh 0.4vh; }
        .fc-icon { font-size: 2.4vh; }
        .fc-hi { font-weight: 600; }
        .fc-lo { color: var(--text-secondary); }
        .fc-temp { font-weight: 500; }
        .fc-badges { display: flex; gap: 0.5vh; flex-wrap: wrap; justify-content: center; }
        .fc-badge { font-size: 1.3vh; font-weight: 600; color: #16213e;
                    padding: 0.1vh 0.7vh; border-radius: 999px; white-space: nowrap; }
        .fc-precip { background: #8ecae6; }
      `}</style>
    </div>
  );
}
