/**
 * Environment, LCARS variant of weather-current + forecast in one frame
 * (rules: the kit's rules/frames.md). Same weather feed.
 *
 * The arm is the row labels, top to bottom. The top bar names the frame;
 * the bottom bar carries the place the readings are for.
 *  - Current conditions: a status line per row in one display panel,
 *    with the temperature as the screen's one large numeral.
 *  - Forecast: day header blocks across the top, each as wide as its
 *    column (today marked), and a readout cell per row and day, drawn as
 *    the default welcome pane draws them: the day's icon with its high
 *    (bold) and low (dim) in one cell, the peak UV in a pill coloured on
 *    the usual UV scale, and an icon with the temperature for each time
 *    of day (an hour already past is estimated from the day's high and
 *    low, as the default pane does).
 * Gusts, a cold low and likely rain take their levels from the lines the feed
 * brings, and every figure its unit (lib/feedCard.ts).
 * Weather too old to be shown as now says so in the bottom bar, and no day
 * is then called today; more than a day old it is drawn dark.
 *
 * layout "wide" is for a frame wider than it is tall (a frame in a
 * stack): the forecast is beside the arm, which labels its rows, and the
 * current conditions are the side area under a header block, each line
 * in its own words: the sky, the numeral beside the feels-like and UV
 * readouts, the wind. The pressure and the humidity are left out, and
 * the forecast has four rows: high and low, UV, noon, evening.
 */

import type { ReactNode } from "react";
import { dayLabel, dayName, daysAhead, estimateTemp, hourOf, peakUv, weatherIcon } from "../lib/weather";
import {
  Caption,
  Frame,
  frameRows,
  ReadingPanel,
  ReadoutGrid,
  Seg,
  stateFor,
  type ReadingLine,
  type ReadoutGridCell,
  type RowDemand,
  type State,
  type FrameShade,
} from "lcars-ai-composer";
import { levelAt, shownAt, type Level } from "../lib/feedCard";
import { useOldData } from "../lib/useFeed";
import { nowDate } from "./clock";
import { Lamp, Stale, type Tone } from "./kit";
import { useLcarsFeed } from "./sample";

interface Hour {
  air_temperature?: number;
  local_day?: number;
  local_hour?: number;
  uv?: number;
  icon?: string;
  conditions?: string;
}

interface Day {
  air_temp_high?: number;
  air_temp_low?: number;
  conditions?: string;
  icon?: string;
  uv_index_max?: number;
  day_num?: number;
  day_start_local?: number;
  precip_probability?: number;
  sunrise?: number;
  sunset?: number;
}

interface Weather {
  location_name?: string;
  current_conditions?: {
    air_temperature?: number;
    feels_like?: number;
    conditions?: string;
    icon?: string;
    relative_humidity?: number;
    uv?: number;
    wind_avg?: number;
    wind_gust?: number;
    wind_direction_cardinal?: string;
    sea_level_pressure?: number;
    pressure_trend?: string;
    dew_point?: number;
    /** The wind from a forecast service; from a station it is wind_avg. The
     *  feed's card says which unit each is in. */
    wind_speed?: number;
    pressure?: number;
  };
  forecast?: { daily?: Day[]; hourly?: Hour[] };
}

const LABEL_W = "11vh";
/** Wide layout: the current conditions' width, and the forecast's rows. */
const NOW_W = "26vh";
/** Rows of the wide frame when nothing says otherwise: the header row
 *  and four of forecast. */
const WIDE_ROWS = 5;
/** Wide: which forecast rows show first as the frame gets rows; they
 *  are drawn in the forecast's own order. */
const WIDE_PRIORITY = ["Hi / Lo", "Precip", "UV peak", "Noon", "Evening", "Morning", "Night", "Sun"];

/** The rows the wide frame needs: the header row and four of forecast,
 *  which is also what its current-conditions panel needs. With more it
 *  shows the rest of the forecast, up to all eight rows. */
export const ENVIRONMENT_DEMAND: RowDemand = { min: WIDE_ROWS, want: WIDE_ROWS, max: 1 + WIDE_PRIORITY.length };

/** An icon slug as words, for feeds whose days carry no conditions text. */
const iconWords = (icon?: string) => icon?.replace(/-(day|night)$/, "").replace(/-/g, " ");
const clock = (epoch?: number) =>
  epoch == null
    ? "--"
    : new Date(epoch * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).replace(/\s?[AP]M$/i, "");

/** What each level of the UV index is called. */
const UV_WORDS: Record<Level, string> = { normal: "Low", concern: "Moderate", warning: "High", serious: "Very high", crisis: "Extreme" };

const PERIODS = [
  { label: "Morning", hour: 8 },
  { label: "Noon", hour: 12 },
  { label: "Evening", hour: 17 },
  { label: "Night", hour: 21 },
];

/** A cell of weather that says nothing of now: its words, with nothing lit. */
const darkCell = ({ glyph, figure, minor, text, pill }: ReadoutGridCell): ReadoutGridCell => ({
  glyph,
  text: [figure ?? text ?? pill, minor].filter(Boolean).join(" / "),
  state: "idle",
});

export function LcarsEnvironmentPane({
  arm = "left",
  railLead,
  railEnd,
  shade = "a",
  place,
  layout = "tall",
  rows: wideRows = WIDE_ROWS,
  armWidth = LABEL_W,
  sun = true,
  feed = "weather",
}: {
  /** Which side the frame's arm is on: the screen's outer side. */
  arm?: "left" | "right";
  /** The arm's width, where a screen sets one for all its arms (SIDE_ARM,
   *  the kit's chrome.tsx). */
  armWidth?: string;
  layout?: "tall" | "wide";
  /** Wide: rows of the whole frame, the header row and the forecast's. */
  rows?: number;
  /** Sunrise and sunset, a forecast row with the longest words: left out
   *  where the columns are too narrow for them. */
  sun?: boolean;
  railLead?: ReactNode;
  railEnd?: ReactNode;
  shade?: FrameShade;
  /** The place the readings are for, when the weather feed does not say. */
  place?: string;
  /** Where the weather is read from. */
  feed?: string;
}) {
  const { data: w, card, sample } = useLcarsFeed<Weather>(feed);
  /** A temperature as people read it. */
  const deg = (path: string, value?: number | null) => {
    const f = shownAt(card, path, value);
    return f == null ? "--" : `${f}°`;
  };
  const level = (path: string, value?: number | null): State => levelAt(card, path, value);
  /** The index for a pill, and the state that colours it. */
  const uvPill = (uv: number) => ({ pill: String(Math.round(uv)), pillState: level("current_conditions.uv", uv) });
  const old = useOldData(feed);
  const gone = !!old?.gone;
  const c = w?.current_conditions;
  // The sample's days are long over: they are shown as if it were the first of them
  const read = w?.forecast?.daily ?? [];
  const days = sample ? read.slice(0, 3) : daysAhead(read, nowDate());
  const hourly = w?.forecast?.hourly ?? [];
  // Current conditions: one status line per arm row.
  const wind = shownAt(card, "current_conditions.wind_avg", c?.wind_avg) ?? shownAt(card, "current_conditions.wind_speed", c?.wind_speed);
  const gust = shownAt(card, "current_conditions.wind_gust", c?.wind_gust) ?? 0;
  const uv = c?.uv ?? 0;
  const pressure = c?.sea_level_pressure ?? c?.pressure;
  const join = (...parts: Array<string | false | null | undefined>) => parts.filter(Boolean).join(" · ");
  // `own` is the line where no arm block labels it (the wide layout).
  const now: Array<{ label: string; line: string; own?: string; tone?: Tone }> = [
    {
      label: "Sky",
      line: c?.conditions ?? (c ? (iconWords(c.icon) ?? "--") : "Awaiting sensor data"),
      tone: c ? "normal" : "idle",
    },
    {
      label: "Wind",
      line: c ? `${c.wind_direction_cardinal ?? ""} ${wind ?? "--"}${gust > (wind ?? 0) ? `–${gust}` : ""} mph`.trim() : "--",
      tone: level("current_conditions.wind_gust", c?.wind_gust),
    },
    {
      label: "Humidity",
      line: c ? join(`${c.relative_humidity ?? "--"}%`, c.dew_point != null && `dew ${deg("current_conditions.dew_point", c.dew_point)}`) : "--",
      own: c ? `Humidity ${c.relative_humidity ?? "--"}%` : "--",
    },
    { label: "Pressure", line: pressure != null ? join(`${Math.round(pressure)} mb`, c?.pressure_trend) : "--" },
    { label: "UV", line: c ? UV_WORDS[levelAt(card, "current_conditions.uv", uv)] : "--" },
  ];

  // Forecast rows: a label and one cell per day.
  const dayUv = (d: Day) => (d.uv_index_max != null ? Math.round(d.uv_index_max) : peakUv(hourly, d));
  // A row no day has a reading for is left out, not filled with dashes.
  const hasPrecip = days.some((d) => d.precip_probability != null);
  type Cell = ReadoutGridCell;
  const period = (label: string, at: number): [string, (d: Day) => Cell] => [
    label,
    (d) => {
      const h = hourOf(hourly, d, at);
      // Hours already past drop out of the hourly feed: estimate them
      const temp = h ? h.air_temperature : estimateTemp(d, at);
      if (temp == null) return { text: "—", state: "idle" };
      return { glyph: h ? weatherIcon(h.icon, h.conditions) : weatherIcon(d.icon, d.conditions), figure: deg("forecast.hourly[].air_temperature", temp) };
    },
  ];
  const daily: Array<[string, (d: Day) => Cell]> = [
    [
      "Hi / Lo",
      (d) => ({
        glyph: weatherIcon(d.icon, d.conditions),
        figure: deg("forecast.daily[].air_temp_high", d.air_temp_high),
        minor: deg("forecast.daily[].air_temp_low", d.air_temp_low),
        minorState: level("forecast.daily[].air_temp_low", d.air_temp_low),
      }),
    ],
    ...(hasPrecip
      ? [
          [
            "Precip",
            (d: Day) => ({
              text: `${d.precip_probability ?? 0}%`,
              state: level("forecast.daily[].precip_probability", d.precip_probability),
            }),
          ] as [string, (d: Day) => Cell],
        ]
      : []),
    ["UV peak", (d) => uvPill(dayUv(d))],
  ];
  const forecast: Array<[string, (d: Day) => Cell]> = [
    ...daily,
    ...(sun ? [["Sun", (d) => ({ text: `${clock(d.sunrise)} – ${clock(d.sunset)}` })] as [string, (d: Day) => Cell]] : []),
    ...PERIODS.map((p) => period(p.label, p.hour)),
  ];

  const wide = layout === "wide";
  // Wide: as many forecast rows as the frame has rows for, the ones that
  // matter most first
  const picked = WIDE_PRIORITY.filter((label) => forecast.some(([l]) => l === label)).slice(0, Math.max(1, wideRows - 1));
  const shownForecast = wide ? forecast.filter(([label]) => picked.includes(label)) : forecast;
  const rows = wide ? frameRows([1 + shownForecast.length]) : frameRows([now.length, 1 + forecast.length]);
  const fc0 = wide ? 0 : now.length;

  // The kit's two widgets draw it (lcars-ai-composer): a reading panel for
  // what it is like now, a readout grid for the days
  const figure = c ? { value: deg("current_conditions.air_temperature", c.air_temperature), state: gone ? ("idle" as const) : level("current_conditions.air_temperature", c.air_temperature) } : undefined;
  const feels = c ? [{ id: "feels", label: "Feels", value: deg("current_conditions.feels_like", c.feels_like) }] : [];
  const lineOf = (r: (typeof now)[number], text: string): ReadingLine => ({
    id: r.label,
    label: r.label,
    text,
    state: gone ? "idle" : r.tone && stateFor(r.tone),
    ...(c && r.label === "Sky" ? { glyph: weatherIcon(c.icon, c.conditions) } : {}),
  });
  // On the arm's rows: a line a reading, the UV's with its pill
  const uvNow = gone ? { pill: uvPill(uv).pill, pillState: "idle" as const } : uvPill(uv);
  const tall = now.map((r) => ({ ...lineOf(r, r.line), ...(c && r.label === "UV" ? uvNow : {}) }));
  // In the side area each line is in its own words: the sky, the wind, and
  // with rows to spare the humidity and the pressure
  const narrow = ["Sky", "Wind", "Humidity", "Pressure"].map((label) => {
    const r = now.find((one) => one.label === label)!;
    return lineOf(r, label === "Sky" || label === "Wind" ? r.line : (r.own ?? `${label} ${r.line}`));
  });
  const grid = {
    name: "Forecast",
    columns: days.map((d, i) => ({
      id: String(i),
      label: sample && i === 0 ? "Today" : old ? dayName(d.day_start_local) : dayLabel(d, i, nowDate()),
    })),
    rows: shownForecast.map(([label, cell]) => ({ id: label, label, small: label === "Sun", cells: days.map((d) => (gone ? darkCell(cell(d)) : cell(d))) })),
  };

  return (
    <Frame
      arm={arm}
      shade={shade}
      // Readings and forecast are fetched over the network
      about="link"
      rows={rows}
      armWidth={armWidth}
      side={wide ? NOW_W : undefined}
      top={
        // The lamp (readings fetched over the network) is at the open end
        // of the top bar where the frame is wide, and of the bottom bar
        // where it is not
        <>
          {wide && arm === "right" && <Lamp feed={feed} signal="link" />}
          {railLead}
          <Seg grow>
            <Caption>Atmospheric</Caption>
          </Seg>
          {wide && arm === "left" && <Lamp feed={feed} signal="link" />}
          {railEnd}
        </>
      }
      bottom={
        <>
          <Seg grow>
            {(sample || w?.location_name || place) && (
              <Caption>{[sample && "Sample data", w?.location_name ?? place].filter(Boolean).join(" · ")}</Caption>
            )}
          </Seg>
          {old && (
            <Seg>
              <Stale feed={feed} />
            </Seg>
          )}
          {!wide && <Lamp feed={feed} signal="link" />}
        </>
      }
    >
      {wide ? (
        <ReadingPanel rows={rows} side="Now" data={{ figure, lines: narrow, boxes: c ? [...feels, { id: "uv", label: "UV", ...uvNow }] : [] }} />
      ) : (
        <ReadingPanel rows={rows} to={fc0 - 1} data={{ figure, lines: tall, boxes: feels }} />
      )}
      <ReadoutGrid rows={rows} from={fc0} main={wide} data={grid} />
    </Frame>
  );
}
