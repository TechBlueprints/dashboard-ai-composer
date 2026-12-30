/**
 * Welcome — hero pane. Faithful port of the original welcome section in
 * dashboards/welcome.html: Airstream banner photo backdrop with dark
 * gradient overlay and 📷 source chip, "Welcome to" eyebrow, Playfair
 * gradient location headline (nearby-place neighborhood → activities
 * city/state cascade), the family's greeting ([dashboard] family_name), date over time, current
 * weather with UV/AQI badges, and the full 3-day forecast grid
 * (Hi/Lo + UV/AQI/pollen badges, Sunrise / Mid-day / Sunset rows).
 * Feeds: weather, nearby-place, activities, airstream-photos, gps.
 * AQI/pollen: client-side Open-Meteo air-quality API, refetched every 30m.
 */

import { Fragment, useEffect, useState } from "react";
import { cssUrl } from "../lib/cssUrl";
import { levelAt, shownAt, type FeedCard, type Level } from "../lib/feedCard";
import { useFeed, useFeedCard } from "../lib/useFeed";
import {
  dayLabel,
  daysAhead,
  estimateTemp,
  hourAt,
  hourOf,
  peakUv,
  weatherIcon,
  type ForecastDay,
  type ForecastHour,
} from "../lib/weather";

interface NearbyPlaceData {
  place?: { name?: string } | null;
}

interface ActivitiesData {
  location_name?: string;
  location_sub?: string;
}

interface GpsData {
  latitude?: number;
  longitude?: number;
}

/** API returns photo objects ({url, title, source}, plus video_url when the
 *  asset is a short clip or live photo); older cached payloads may be plain
 *  URL strings. Handle both (legacy loadAirstreamBanner). */
type Photo =
  | string
  | { url?: string; title?: string; source?: string; video_url?: string };

interface PhotosData {
  photos?: Photo[];
}

interface WeatherData {
  current_conditions?: {
    air_temperature?: number;
    feels_like?: number;
    conditions?: string;
    icon?: string;
    uv?: number;
  };
  forecast?: {
    daily?: ForecastDay[];
    hourly?: ForecastHour[];
  };
}

interface AqiData {
  hourly?: {
    time?: string[];
    us_aqi?: (number | null)[];
    grass_pollen?: (number | null)[];
    ragweed_pollen?: (number | null)[];
  };
}

const EMPTY_AQI: AqiData = {
  hourly: { us_aqi: [], grass_pollen: [], ragweed_pollen: [], time: [] },
};

/** Original: weatherIcons[slug] || '🌤️' (shared map matches on every known
 *  slug; only the unknown-slug fallback differs — remap 🌡️ → 🌤️). */
function iconFor(slug?: string): string {
  const emoji = weatherIcon(slug);
  return emoji === "🌡️" ? "🌤️" : emoji;
}

/** The class of each level of the UV index. */
const UV_CLASS: Record<Level, string> = {
  normal: "uv-low",
  concern: "uv-moderate",
  warning: "uv-high",
  serious: "uv-very-high",
  crisis: "uv-extreme",
};
const uvClass = (card: FeedCard | null, uv: number) => UV_CLASS[levelAt(card, "current_conditions.uv", uv)];

function getAqiClass(aqi: number): string {
  if (aqi <= 50) return "aqi-good";
  if (aqi <= 100) return "aqi-moderate";
  if (aqi <= 150) return "aqi-sensitive";
  if (aqi <= 200) return "aqi-unhealthy";
  if (aqi <= 300) return "aqi-very-unhealthy";
  return "aqi-hazardous";
}

function getPollenClass(pollen: number): string {
  if (pollen <= 20) return "pollen-low";
  if (pollen <= 80) return "pollen-moderate";
  if (pollen <= 200) return "pollen-high";
  return "pollen-very-high";
}

/** h:mma format used by the Sunrise/Mid-day/Sunset row labels. */
function formatHour(date: Date | null): string {
  if (!date) return "";
  const h = date.getHours();
  const m = date.getMinutes();
  const ampm = h >= 12 ? "p" : "a";
  const hour12 = h % 12 || 12;
  return `${hour12}:${m.toString().padStart(2, "0")}${ampm}`;
}

/** The dashboard's own date, `dayOffset` days from today, as YYYY-MM-DD.
 *  Not toISOString(): that is the UTC date, which in the evening here is
 *  already tomorrow's. Open-Meteo's times are local (timezone=auto). */
function localDay(dayOffset: number): string {
  const d = new Date();
  d.setDate(d.getDate() + dayOffset);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** Peak AQI for a day (offset from today) from Open-Meteo hourly data. */
function getPeakAqiForDay(aqiData: AqiData, dayOffset: number): number | null {
  const aqiHourly = aqiData.hourly?.us_aqi || [];
  const times = aqiData.hourly?.time || [];
  if (!aqiHourly.length) return null;

  const targetDay = localDay(dayOffset);

  let peakAqi = 0;
  for (let i = 0; i < times.length; i++) {
    const v = aqiHourly[i];
    if (times[i].startsWith(targetDay) && v != null) {
      peakAqi = Math.max(peakAqi, v);
    }
  }
  return peakAqi || null;
}

/** Peak combined grass+ragweed pollen for a day. */
function getPeakPollenForDay(
  aqiData: AqiData,
  dayOffset: number,
): number | null {
  const grass = aqiData.hourly?.grass_pollen || [];
  const ragweed = aqiData.hourly?.ragweed_pollen || [];
  const times = aqiData.hourly?.time || [];
  if (!grass.length && !ragweed.length) return null;

  const targetDay = localDay(dayOffset);

  let peakPollen = 0;
  for (let i = 0; i < times.length; i++) {
    if (times[i].startsWith(targetDay)) {
      const g = grass[i] || 0;
      const r = ragweed[i] || 0;
      peakPollen = Math.max(peakPollen, g + r);
    }
  }
  return peakPollen > 0 ? Math.round(peakPollen) : null;
}

/** Current-hour US AQI from the Open-Meteo hourly series (timezone=auto,
 *  so times are local — match on the local YYYY-MM-DDTHH:00 key). */
function getCurrentAqi(aqiData: AqiData, now: Date): number | null {
  const times = aqiData.hourly?.time || [];
  const vals = aqiData.hourly?.us_aqi || [];
  if (!times.length) return null;
  const p = (n: number) => String(n).padStart(2, "0");
  const key = `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}T${p(now.getHours())}:00`;
  const idx = times.indexOf(key);
  const v = idx >= 0 ? vals[idx] : null;
  return v != null ? Math.round(v) : null;
}

export function WelcomePane() {
  const weather = useFeed<WeatherData>("weather");
  const card = useFeedCard("weather");
  const nearby = useFeed<NearbyPlaceData>("nearby-place");
  const activities = useFeed<ActivitiesData>("activities");
  const photosData = useFeed<PhotosData>("airstream-photos");
  const gps = useFeed<GpsData>("gps");

  // Clock — original updateDateTime ran every second.
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  // Banner photo — rotate to the next photo every 5 minutes.
  const [photoIdx, setPhotoIdx] = useState(0);
  const photos = photosData?.photos ?? [];
  const photoCount = photos.length;
  useEffect(() => {
    if (photoCount < 2) return;
    const timer = window.setInterval(
      () => setPhotoIdx((i) => i + 1),
      5 * 60 * 1000,
    );
    return () => clearInterval(timer);
  }, [photoCount]);

  // AQI + pollen from Open-Meteo (original loadWeather AQI fetch), refetched
  // every 30 minutes. Keyed on rounded GPS so feed jitter doesn't re-trigger.
  const [aqiData, setAqiData] = useState<AqiData>(EMPTY_AQI);
  const lat =
    gps?.latitude != null ? Math.round(gps.latitude * 100) / 100 : null;
  const lon =
    gps?.longitude != null ? Math.round(gps.longitude * 100) / 100 : null;
  useEffect(() => {
    if (lat == null || lon == null) return;
    let cancelled = false;
    const load = async () => {
      try {
        const aqiUrl = `https://air-quality-api.open-meteo.com/v1/air-quality?latitude=${lat}&longitude=${lon}&hourly=us_aqi,grass_pollen,ragweed_pollen&forecast_days=3&timezone=auto`;
        const res = await fetch(aqiUrl);
        if (res.ok) {
          const json = (await res.json()) as AqiData;
          if (!cancelled) setAqiData(json);
        }
      } catch (e) {
        console.error("AQI fetch error:", e);
      }
    };
    load();
    const timer = window.setInterval(load, 30 * 60 * 1000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [lat, lon]);

  // ---- Banner photo + source chip (original loadAirstreamBanner) ----
  const photo: Photo | null = photoCount ? photos[photoIdx % photoCount] : null;
  const photoUrl = (typeof photo === "string" ? photo : photo?.url) || null;
  let source = "unknown";
  if (photo && typeof photo !== "string" && photo.source) source = photo.source;
  if (source === "unknown" && photoUrl) {
    if (photoUrl.includes("flickr")) source = "flickr";
    else if (photoUrl.includes("wikimedia")) source = "wikimedia";
    else if (photoUrl.includes("unsplash")) source = "unsplash";
  }
  const bgStyle = photoUrl
    ? { backgroundImage: cssUrl(photoUrl) }
    : undefined;

  // ---- Location headline/subtitle (original updateLocationName) ----
  const nearbyPlace = nearby?.place?.name || null;
  const locationName = activities?.location_name || "Your Location";
  const locationSub = activities?.location_sub || "";
  const familyName = useFeed<{ family_name?: string }>("config")?.family_name;
  let headline = "Loading...";
  let subtitle = "";
  if (nearby !== null || activities !== null) {
    // - If reverse geocode returned a neighborhood name (no ", " — not
    //   "City, State"), use it as the headline and show the city as subtitle.
    // - Otherwise fall back to city name as headline.
    const isNeighborhood = !!nearbyPlace && !nearbyPlace.includes(", ");
    if (isNeighborhood && nearbyPlace) {
      headline = nearbyPlace;
      subtitle = locationName !== "Your Location" ? locationName : "";
    } else if (locationName && locationName !== "Your Location") {
      headline = locationName;
      subtitle = locationSub || nearbyPlace || "";
    } else if (nearbyPlace) {
      headline = nearbyPlace;
      subtitle = "";
    } else {
      headline = locationName;
      subtitle = "";
    }
    // Never repeat the headline in the subtitle
    if (subtitle === headline) subtitle = "";
  }

  // ---- Date/time (original updateDateTime: date above time) ----
  const dateStr = now.toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  });
  const timeStr = now.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });

  // ---- Current conditions ----
  const current = weather?.current_conditions;
  const tempF = shownAt(card, "current_conditions.air_temperature", current?.air_temperature);
  const feelsF = shownAt(card, "current_conditions.feels_like", current?.feels_like);
  const uvNow = current ? current.uv || 0 : null;
  const aqiNow = getCurrentAqi(aqiData, now);

  // ---- Forecast grid (original loadWeather grid builder) ----
  const hourly = weather?.forecast?.hourly || [];
  const daily = daysAhead(weather?.forecast?.daily || [], now);

  // Get sunrise/sunset times from first day
  const day0 = daily[0];
  const sunriseDateGrid =
    day0?.sunrise != null ? new Date(day0.sunrise * 1000) : null;
  const sunsetDateGrid =
    day0?.sunset != null ? new Date(day0.sunset * 1000) : null;
  const sunriseHour = day0?.sunrise != null ? hourAt(day0, day0.sunrise) : 7;
  const sunsetHour = day0?.sunset != null ? hourAt(day0, day0.sunset) : 17;

  // Calculate actual midpoint between sunrise and sunset
  const middayDate =
    day0?.sunrise != null && day0?.sunset != null
      ? new Date(((day0.sunrise + day0.sunset) / 2) * 1000)
      : null;
  const middayHour = day0 && middayDate ? hourAt(day0, middayDate.getTime() / 1000) : 12;

  const sunriseTimeGrid = formatHour(sunriseDateGrid);
  const sunsetTimeGrid = formatHour(sunsetDateGrid);
  const middayTime = middayDate ? formatHour(middayDate) : "12:00p";

  // Time periods: Sunrise, Mid-day, Sunset (no midnight)
  const timePeriods = [
    { name: `🌅 Sunrise ${sunriseTimeGrid}`, hour: sunriseHour },
    { name: `☀️ Mid-day ${middayTime}`, hour: middayHour },
    { name: `🌇 Sunset ${sunsetTimeGrid}`, hour: sunsetHour },
  ];

  return (
    <div className="pane pane-borderless welcome-pane" style={bgStyle}>
      {/* No chip without a photo: the travel dashboard has no banner feed */}
      {photoUrl && <div className="airstream-source">📷 {source}</div>}
      <div className="welcome-content">
        <div className="welcome-to">Welcome to</div>
        <div className="location-name">{headline}</div>
        <div className="location-sub">{subtitle}</div>
        {familyName && (
          <div className="family-name">
            <strong>{familyName}</strong> Family!
          </div>
        )}
        <div className="datetime-section">
          <div className="current-date">{dateStr}</div>
          <div className="current-time">{timeStr}</div>
        </div>
        <div className="weather-section">
          <div className="current-weather">
            <span className="weather-icon">
              {current ? iconFor(current.icon) : "🌤️"}
            </span>
            <span className="weather-temp">
              {tempF != null ? `${tempF}°F` : "--°"}
            </span>
            <div className="weather-details">
              <div className="weather-condition">
                {current?.conditions || "Loading..."}
              </div>
              <div className="weather-feels">
                <span>Feels {feelsF != null ? feelsF : "--"}°</span>
                {" · "}
                <span className="uv-inline">
                  UV{" "}
                  <span
                    className={`uv-value ${uvNow != null ? uvClass(card, uvNow) : "uv-low"}`}
                  >
                    {uvNow != null ? uvNow : "--"}
                  </span>
                </span>
                {" · "}
                <span className="aqi-inline">
                  AQI{" "}
                  <span
                    className={`aqi-value ${aqiNow != null ? getAqiClass(aqiNow) : "aqi-good"}`}
                  >
                    {aqiNow != null ? aqiNow : "--"}
                  </span>
                </span>
              </div>
            </div>
          </div>
          {daily.length > 0 && (
            <div className="forecast-grid" style={{ gridTemplateColumns: `auto repeat(${daily.length}, 1fr)` }}>
              {/* Header row */}
              <div />
              {daily.map((day, i) => (
                <div className="forecast-header" key={`hdr-${i}`}>
                  {dayLabel(day, i, now)}
                </div>
              ))}
              {/* High/Low row with UV, AQI, and Pollen */}
              <div className="forecast-time-label">Hi / Lo</div>
              {daily.map((day, dayIdx) => {
                const highF = shownAt(card, "forecast.daily[].air_temp_high", day.air_temp_high);
                const lowF = shownAt(card, "forecast.daily[].air_temp_low", day.air_temp_low);
                const uv = peakUv(hourly, day);
                const peakAqi = getPeakAqiForDay(aqiData, dayIdx);
                const peakPollen = getPeakPollenForDay(aqiData, dayIdx);
                return (
                  <div
                    className="forecast-cell forecast-hilo"
                    key={`hilo-${dayIdx}`}
                  >
                    <span className="forecast-cell-icon">
                      {iconFor(day.icon)}
                    </span>
                    <span className="forecast-high">
                      {highF != null ? highF : "--"}°
                    </span>
                    <span className="forecast-low">
                      /{lowF != null ? lowF : "--"}°
                    </span>
                    <div className="forecast-badges">
                      <span className={`forecast-uv ${uvClass(card, uv)}`}>
                        UV {uv}
                      </span>
                      {peakAqi != null && (
                        <span className={`forecast-uv ${getAqiClass(peakAqi)}`}>
                          AQI {peakAqi}
                        </span>
                      )}
                      {peakPollen != null && (
                        <span
                          className={`forecast-uv ${getPollenClass(peakPollen)}`}
                        >
                          🌿 {peakPollen}
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
              {/* Time period rows */}
              {timePeriods.map((period, pi) => (
                <Fragment key={`period-${pi}`}>
                  <div className="forecast-time-label">{period.name}</div>
                  {daily.map((day, dayIdx) => {
                    // An hour that is over is not in the forecast: an estimate from the day's high and low
                    const hour = hourOf(hourly, day, period.hour);
                    const temp = shownAt(card, "forecast.hourly[].air_temperature", hour ? hour.air_temperature : estimateTemp(day, period.hour));
                    return (
                      <div className="forecast-cell" key={`p${pi}-d${dayIdx}`}>
                        <span className="forecast-cell-icon">{iconFor((hour ?? day).icon)}</span>
                        <span className="forecast-cell-temp">{temp != null ? temp : "--"}°</span>
                      </div>
                    );
                  })}
                </Fragment>
              ))}
            </div>
          )}
        </div>
      </div>

      <style>{`
        .pane.welcome-pane {
            border-radius: 1.5vh;
            padding: 2vh 2vw;
            display: flex;
            flex-direction: column;
            justify-content: center;
            align-items: center;
            position: relative;
            overflow: hidden;
            border: 1px solid rgba(255, 255, 255, 0.08);
            background-color: #0a0a1a;
            background-size: cover;
            background-position: center center;
            background-repeat: no-repeat;
        }

        .pane.welcome-pane::before {
            content: '';
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            bottom: 0;
            background: linear-gradient(to bottom,
                rgba(10, 10, 15, 0.6) 0%,
                rgba(10, 10, 15, 0.75) 40%,
                rgba(10, 10, 15, 0.9) 100%);
            z-index: 0;
        }

        .pane.welcome-pane > * {
            position: relative;
            z-index: 1;
        }

        .welcome-pane .airstream-source {
            position: absolute;
            bottom: 1vh;
            left: 1vw;
            font-size: 1.2vh;
            color: rgba(255, 200, 100, 0.8);
            font-family: monospace;
            z-index: 10;
        }

        .welcome-pane .welcome-content {
            position: relative;
            z-index: 1;
            text-align: center;
        }

        .welcome-pane .welcome-to {
            font-size: 1.6vh;
            color: rgba(255, 255, 255, 0.5);
            letter-spacing: 0.4em;
            text-transform: uppercase;
            margin-bottom: 0.8vh;
        }

        .welcome-pane .location-name {
            font-family: 'Playfair Display Variable', 'Playfair Display', serif;
            font-size: min(5vh, 5vw);
            font-weight: 700;
            line-height: 1.1;
            padding-bottom: 0.12em; /* the clipped gradient would cut a "g" */
            margin-bottom: 0.3vh;
            background: linear-gradient(135deg, #fff 0%, #a78bfa 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .welcome-pane .location-sub {
            font-size: 1.8vh;
            color: rgba(255, 255, 255, 0.6);
            margin-bottom: 1vh;
        }

        .welcome-pane .family-name {
            font-size: 2.5vh;
            color: rgba(255, 255, 255, 0.9);
            font-weight: 300;
        }

        .welcome-pane .family-name strong {
            color: #c4b5fd;
            font-weight: 600;
        }

        .welcome-pane .datetime-section {
            margin-top: 1.5vh;
            padding-top: 1.5vh;
            border-top: 1px solid rgba(255, 255, 255, 0.1);
            text-align: center;
        }

        .welcome-pane .current-date {
            font-size: 1.6vh;
            color: rgba(255, 255, 255, 0.7);
            margin-bottom: 0.3vh;
        }

        .welcome-pane .current-time {
            font-size: 3vh;
            font-weight: 600;
            color: #fff;
            font-variant-numeric: tabular-nums;
        }

        .welcome-pane .weather-section {
            margin-top: 1vh;
            padding-top: 1vh;
            border-top: 1px solid rgba(255, 255, 255, 0.1);
        }

        .welcome-pane .current-weather {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 1vw;
            margin-bottom: 0.8vh;
        }

        .welcome-pane .weather-icon {
            font-size: 3.5vh;
        }

        .welcome-pane .weather-temp {
            font-size: 3.5vh;
            font-weight: 700;
            color: #fff;
        }

        .welcome-pane .weather-details {
            text-align: left;
        }

        .welcome-pane .weather-condition {
            font-size: 1.5vh;
            color: rgba(255, 255, 255, 0.8);
        }

        .welcome-pane .weather-feels {
            font-size: 1.2vh;
            color: rgba(255, 255, 255, 0.5);
        }

        .welcome-pane .uv-inline {
            white-space: nowrap;
        }

        .welcome-pane .uv-value, .welcome-pane .aqi-value {
            padding: 0.2vh 0.5vw;
            border-radius: 0.3vh;
            font-weight: 600;
            font-size: 1.1vh;
        }

        .welcome-pane .uv-low { background: #22c55e; color: #000; }
        .welcome-pane .uv-moderate { background: #eab308; color: #000; }
        .welcome-pane .uv-high { background: #f97316; color: #000; }
        .welcome-pane .uv-very-high { background: #ef4444; color: #fff; }
        .welcome-pane .uv-extreme { background: #a855f7; color: #fff; }

        /* AQI colors: Good (0-50), Moderate (51-100), Unhealthy Sensitive (101-150), Unhealthy (151-200), Very Unhealthy (201-300), Hazardous (301+) */
        .welcome-pane .aqi-good { background: #22c55e; color: #000; }
        .welcome-pane .aqi-moderate { background: #eab308; color: #000; }
        .welcome-pane .aqi-sensitive { background: #f97316; color: #000; }
        .welcome-pane .aqi-unhealthy { background: #ef4444; color: #fff; }
        .welcome-pane .aqi-very-unhealthy { background: #8b5cf6; color: #fff; }
        .welcome-pane .aqi-hazardous { background: #7f1d1d; color: #fff; }

        /* Pollen colors: Low (0-20), Moderate (21-80), High (81-200), Very High (201+) */
        .welcome-pane .pollen-low { background: #22c55e; color: #000; }
        .welcome-pane .pollen-moderate { background: #eab308; color: #000; }
        .welcome-pane .pollen-high { background: #f97316; color: #000; }
        .welcome-pane .pollen-very-high { background: #ef4444; color: #fff; }

        .welcome-pane .forecast-badges {
            display: flex;
            gap: 0.3vw;
            flex-wrap: wrap;
            justify-content: center;
        }

        .welcome-pane .forecast-grid {
            display: grid;
            grid-template-columns: auto repeat(3, 1fr);
            gap: 0.3vh 0.6vw;
            font-size: 1.1vh;
        }

        .welcome-pane .forecast-header {
            text-align: center;
            color: rgba(255, 255, 255, 0.7);
            font-weight: 600;
            padding-bottom: 0.3vh;
            border-bottom: 1px solid rgba(255, 255, 255, 0.1);
        }

        .welcome-pane .forecast-time-label {
            color: rgba(255, 255, 255, 0.5);
            text-transform: uppercase;
            font-size: 1vh;
            letter-spacing: 0.05em;
            display: flex;
            align-items: center;
            padding-right: 0.5vw;
        }

        .welcome-pane .forecast-cell {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 0.3vw;
            padding: 0.3vh 0;
            background: rgba(255, 255, 255, 0.03);
            border-radius: 0.4vh;
        }

        .welcome-pane .forecast-cell-icon {
            font-size: 1.6vh;
        }

        .welcome-pane .forecast-cell-temp {
            font-size: 1.2vh;
            color: #fff;
            font-weight: 500;
        }

        .welcome-pane .forecast-hilo {
            background: rgba(255, 255, 255, 0.06);
        }

        .welcome-pane .forecast-high {
            color: #fbbf24;
            font-weight: 600;
            font-size: 1.2vh;
        }

        .welcome-pane .forecast-low {
            color: rgba(255, 255, 255, 0.5);
            font-size: 1.2vh;
        }

        .welcome-pane .forecast-uv {
            font-size: 0.9vh;
            padding: 0.15vh 0.4vw;
            border-radius: 0.3vh;
            margin-left: 0.3vw;
            font-weight: 600;
        }

        /* Short boxes: drop the Sunrise / Mid-day / Sunset rows so the pane
           fits. Grid children 1-8 are the corner spacer, 3 day headers, the
           "Hi / Lo" label and its 3 cells; everything after is a time row. */
        /* Shorter than its usual box: date and time share a line */
        @container (max-height: 500px) {
            .pane.welcome-pane { padding: 1vh 2vw; }
            .welcome-pane .welcome-to { display: none; }
            .welcome-pane .location-sub { margin-bottom: 0.4vh; }
            .welcome-pane .datetime-section {
                display: flex; justify-content: center; align-items: baseline;
                gap: 1.6vw; margin-top: 0.8vh; padding-top: 0.8vh;
            }
        }

        @container (max-height: 400px) {
            .welcome-pane .forecast-grid > :nth-child(n + 9) {
                display: none;
            }
        }
      `}</style>
    </div>
  );
}
