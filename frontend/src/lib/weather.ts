/**
 * What the panes and the looks share about the `weather` feed: a picture for its words, and what its
 * forecast says of a day and an hour. The forecast begins with the day and the hour it was read at, so
 * neither is found by its place in the list: after midnight, and for as long as the source does not
 * answer, the first day is over.
 */

/** An hour of the forecast, as far as the panes read it. */
export interface ForecastHour {
  air_temperature?: number;
  conditions?: string;
  icon?: string;
  /** Day of the month, and hour, at the place. */
  local_day?: number;
  local_hour?: number;
  uv?: number;
}

/** A day of it. */
export interface ForecastDay {
  air_temp_high?: number;
  air_temp_low?: number;
  conditions?: string;
  icon?: string;
  /** Day of the month, and the second it starts, at the place. */
  day_num?: number;
  day_start_local?: number;
  precip_probability?: number;
  sunrise?: number;
  sunset?: number;
}

/** Icon slug (Tempest's, and those of the older sources) → emoji. */
const ICONS: Record<string, string> = {
  "clear-day": "☀️",
  "clear-night": "🌙",
  cloudy: "☁️",
  foggy: "🌫️",
  "partly-cloudy-day": "⛅",
  "partly-cloudy-night": "☁️",
  "possibly-rainy-day": "🌦️",
  "possibly-rainy-night": "🌧️",
  "possibly-sleet-day": "🌨️",
  "possibly-sleet-night": "🌨️",
  "possibly-snow-day": "🌨️",
  "possibly-snow-night": "🌨️",
  "possibly-thunderstorm-day": "⛈️",
  "possibly-thunderstorm-night": "⛈️",
  rainy: "🌧️",
  sleet: "🌨️",
  snow: "❄️",
  thunderstorm: "⛈️",
  windy: "💨",
  rain: "🌧️",
  fog: "🌫️",
  wind: "💨",
};

export function weatherIcon(icon?: string, condition?: string): string {
  if (icon && ICONS[icon]) return ICONS[icon];
  const text = (condition || "").toLowerCase();
  if (text.includes("thunder")) return "⛈️";
  if (text.includes("snow")) return "❄️";
  if (text.includes("rain") || text.includes("shower")) return "🌧️";
  if (text.includes("fog") || text.includes("mist")) return "🌫️";
  if (text.includes("cloud")) return "⛅";
  if (text.includes("clear") || text.includes("sun")) return "☀️";
  return "🌡️";
}

const DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** The weekday of a day of the forecast, from the second it starts at the place. Its noon is asked
 *  for: where the display's clock is set further west, the place's midnight is still the day before. */
export function dayName(dayStart?: number | null): string {
  return dayStart == null ? "--" : DAY_NAMES[new Date((dayStart + 12 * 3600) * 1000).getDay()];
}

/** The next days, beginning with the one it is now. A day is over when the next one has begun. Where all
 *  of them are over the list is given as it is: there is nothing newer to show. */
export function daysAhead<D extends ForecastDay>(days: D[], now: Date, most = 3): D[] {
  const begun = days.filter((day) => day.day_start_local != null && day.day_start_local * 1000 <= now.getTime());
  const today = begun[begun.length - 1];
  return days.slice(today && !isOver(today, now) ? days.indexOf(today) : 0).slice(0, most);
}

/** What stands over a day of that list: "Today" for the first one, unless it is over, and else its name. */
export function dayLabel(day: ForecastDay, index: number, now: Date): string {
  return index === 0 && !isOver(day, now) ? "Today" : dayName(day.day_start_local);
}

/** A day has 25 hours where the clocks go back. */
function isOver(day: ForecastDay, now: Date): boolean {
  return day.day_start_local != null && (day.day_start_local + 25 * 3600) * 1000 <= now.getTime();
}

/** The forecast for an hour of a day, or undefined: the hours before it was read are not in it. */
export function hourOf(hourly: ForecastHour[], day: ForecastDay, hour: number): ForecastHour | undefined {
  return day.day_num == null ? undefined : hourly.find((h) => h.local_day === day.day_num && h.local_hour === hour);
}

/** The highest UV of a day's hours that are still to come. */
export function peakUv(hourly: ForecastHour[], day: ForecastDay): number {
  const hours = hourly.filter((h) => day.day_num != null && h.local_day === day.day_num
    && (h.local_hour ?? 0) >= 6 && (h.local_hour ?? 0) <= 18);
  return Math.round(Math.max(0, ...hours.map((h) => h.uv ?? 0)));
}

/** The hour it is at the place at a second of that day. The display's clock tells it where its midnight is
 *  the place's; where the two are set apart, it is the hours since the day began. */
export function hourAt(day: ForecastDay, second: number): number {
  const begun = day.day_start_local;
  if (begun != null) {
    const midnight = new Date(begun * 1000);
    if (midnight.getHours() || midnight.getMinutes()) return Math.floor((second - begun) / 3600);
  }
  return new Date(second * 1000).getHours();
}

/** The temperature of an hour that is not in it, from the day's high and low. */
export function estimateTemp(day: ForecastDay, hour: number): number | null {
  const hi = day.air_temp_high;
  const lo = day.air_temp_low;
  if (hi == null || lo == null) return null;
  const sunriseH = day.sunrise != null ? hourAt(day, day.sunrise) : 7;
  const sunsetH = day.sunset != null ? hourAt(day, day.sunset) : 20;
  const midH = Math.round((sunriseH + sunsetH) / 2);
  if (hour <= sunriseH) return lo;
  if (Math.abs(hour - midH) <= 1) return hi;
  if (hour >= sunsetH) return (hi + lo) / 2;
  const progress = Math.min(1, Math.max(0, (hour - sunriseH) / Math.max(1, midH - sunriseH)));
  return lo + progress * (hi - lo);
}
