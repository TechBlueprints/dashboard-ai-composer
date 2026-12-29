/** The words of the forecast: a picture for each, and the right day and hour under it.
 *
 *     node --test "frontend/tests/*.test.ts"     (Node 22.18 or later)
 */
import assert from "node:assert/strict";
import test from "node:test";

import { dayLabel, dayName, daysAhead, estimateTemp, hourAt, hourOf, peakUv, weatherIcon } from "../src/lib/weather.ts";

/** A display whose clock is set to a zone. */
function inZone(zone: string, say: () => void) {
  const before = process.env.TZ;
  process.env.TZ = zone;
  try {
    say();
  } finally {
    if (before === undefined) delete process.env.TZ;
    else process.env.TZ = before;
  }
}

test("a day has its own name where the display's clock is set further west than the place", () => {
  // Midnight at the start of Tuesday 14 July 2026 in Berlin is still Monday evening in Denver
  const tuesday = Date.UTC(2026, 6, 13, 22) / 1000;
  for (const zone of ["Europe/Berlin", "America/Chicago", "America/New_York", "Pacific/Honolulu"]) {
    inZone(zone, () => assert.equal(dayName(tuesday), "Tue", zone));
  }
  inZone("America/Chicago", () => assert.equal(new Date(tuesday * 1000).getDay(), 1));
  assert.equal(dayName(undefined), "--");
});

test("every sky the forecast can name has its picture", () => {
  assert.equal(weatherIcon("possibly-thunderstorm-day"), "⛈️");
  assert.equal(weatherIcon("possibly-snow-night"), "🌨️");
  assert.equal(weatherIcon("possibly-sleet-day"), "🌨️");
  assert.equal(weatherIcon("clear-night"), "🌙");
  // A slug nobody knows yet: the words say it
  assert.equal(weatherIcon("volcanic", "Light Rain Showers"), "🌧️");
  assert.equal(weatherIcon("volcanic"), "🌡️");
});

/** Days as a source gives them, from the first one's midnight at the place (UTC here). */
const FIRST = Date.UTC(2026, 6, 13);   // a Monday
const HOUR = 3_600_000;
const days = (n: number) => Array.from({ length: n }, (_, i) => ({ day_num: 13 + i, day_start_local: FIRST / 1000 + i * 86_400 }));
const heads = (list: ReturnType<typeof days>, now: Date) => daysAhead(list, now).map((day, i) => dayLabel(day, i, now));

test("the days move on at midnight, before the next forecast is there", () => {
  inZone("UTC", () => {
    assert.deepEqual(heads(days(10), new Date(FIRST + 23.9 * HOUR)), ["Today", "Tue", "Wed"]);
    assert.deepEqual(heads(days(10), new Date(FIRST + 24 * HOUR)), ["Today", "Wed", "Thu"]);
    assert.deepEqual(daysAhead(days(10), new Date(FIRST + 24 * HOUR)).map((d) => d.day_num), [14, 15, 16]);
    // Read three days ago
    assert.deepEqual(heads(days(10), new Date(FIRST + 80 * HOUR)), ["Today", "Fri", "Sat"]);
    // The display's clock is behind
    assert.deepEqual(heads(days(10), new Date(FIRST - 5 * HOUR)), ["Today", "Tue", "Wed"]);
  });
});

test("a forecast that is over whole stands, and calls no day today", () => {
  inZone("UTC", () => assert.deepEqual(heads(days(3), new Date(FIRST + 300 * HOUR)), ["Mon", "Tue", "Wed"]));
});

test("a source that does not say when its days start is taken in its order", () => {
  const now = new Date(FIRST);
  assert.deepEqual(daysAhead([{ day_num: 1 }, { day_num: 2 }], now).map((d, i) => dayLabel(d, i, now)), ["Today", "--"]);
  assert.deepEqual(daysAhead([], now), []);
});

test("the day the clocks go back has an hour more", () => {
  // 1 November 2026 in New York: midnight to midnight is 04:00 to 05:00 the next day, UTC
  const long = [{ day_start_local: Date.UTC(2026, 10, 1, 4) / 1000 }];
  assert.equal(dayLabel(long[0], 0, new Date(Date.UTC(2026, 10, 2, 4, 30))), "Today");
  assert.notEqual(dayLabel(long[0], 0, new Date(Date.UTC(2026, 10, 2, 5))), "Today");
});

test("an hour is found by its day, not by its place in the list", () => {
  // Read on Monday at 18:00: the first noon in the list is Tuesday's
  const hourly = Array.from({ length: 48 }, (_, i) => ({
    local_day: 13 + Math.floor((18 + i) / 24), local_hour: (18 + i) % 24, air_temperature: i, uv: i / 10,
  }));
  const [monday, tuesday, wednesday] = days(3);
  assert.equal(hourOf(hourly, monday, 12), undefined);
  assert.equal(hourOf(hourly, tuesday, 12)?.air_temperature, 18);
  assert.equal(hourOf(hourly, wednesday, 12)?.air_temperature, 42);
  assert.equal(hourOf(hourly, {}, 12), undefined);
  assert.equal(peakUv(hourly, tuesday), 2);   // 18:00: 2.4
  assert.equal(peakUv([], tuesday), 0);
});

test("an hour that is over is estimated from the day's high and low", () => {
  inZone("UTC", () => {
    const day = { air_temp_high: 30, air_temp_low: 10, sunrise: (FIRST + 6 * HOUR) / 1000, sunset: (FIRST + 20 * HOUR) / 1000 };
    assert.deepEqual([5, 8, 13, 21].map((hour) => Math.round(estimateTemp(day, hour)!)), [10, 16, 30, 20]);
    assert.equal(estimateTemp({}, 8), null);
  });
});

test("sunrise is at the place's hour, whatever zone the display's clock is set to", () => {
  // Berlin, 14 July 2026: the sun is up from 5:02 to 21:25
  const day = { day_start_local: Date.UTC(2026, 6, 13, 22) / 1000, sunrise: Date.UTC(2026, 6, 14, 3, 2) / 1000, sunset: Date.UTC(2026, 6, 14, 19, 25) / 1000, air_temp_high: 30, air_temp_low: 14 };
  for (const zone of ["Europe/Berlin", "America/Chicago", "Asia/Kolkata", "Pacific/Auckland"]) {
    inZone(zone, () => {
      assert.deepEqual([hourAt(day, day.sunrise), hourAt(day, day.sunset)], [5, 21], zone);
      assert.deepEqual([estimateTemp(day, 5), estimateTemp(day, 13), estimateTemp(day, 21)], [14, 30, 22], zone);
    });
  }
  // Without the day's start the display's clock is all there is
  inZone("Europe/Berlin", () => assert.equal(hourAt({}, day.sunrise), 5));
  // The clocks go forward at 2: the sun is up at 7, six hours after midnight
  inZone("America/Chicago", () => assert.equal(hourAt({ day_start_local: Date.UTC(2026, 2, 8, 6) / 1000 }, Date.UTC(2026, 2, 8, 12, 20) / 1000), 7));
});
