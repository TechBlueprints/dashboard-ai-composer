/**
 * Power, LCARS variant of victron-power (rules: the kit's rules/frames.md).
 * Modelled on the EPS power screen in the credits: two frames back to
 * back, sharing a spine.
 *
 *  - Resources frame (opens left): scale gauges in two bands, each
 *    cluster under a header block as wide as its gauges. Its arm is the
 *    spine's label column.
 *  - Distribution frame (opens right): its arm is the spine's value
 *    column. Each row's content sits beside it: status lines for bank,
 *    shore and charger; a bar gauge for each flow and temperature.
 *    An idle row is a label with no value block. DC-DC converters are
 *    the dot row in the bottom bar.
 *
 * Same feed as the plain pane, and the same lines, which come with the feed
 * (lib/feedCard.ts): four steps past normal where the plain pane has two.
 *
 * Readings too old to be shown as now say so in the bottom bar. More than a
 * day old, or never read (the fallback in the server's configuration), they
 * are drawn dark as well: no level is lit and none warns.
 *
 * The same readings in frames that stand alone, for a screen made of
 * columns: LcarsPowerFrames.tsx.
 */

import { Fragment, type ReactNode } from "react";
import {
  isFuelTank,
  meanCharge,
  type Battery,
  type Tank,
  type VictronData,
} from "../panes/VictronPowerPane";
import {
  ArmBlock,
  BarGauge,
  Caption,
  Dots,
  FitLine,
  Frame,
  type FrameShade,
  frameRows,
  GaugeBand,
  type GaugeSpec,
  KeyStrip,
  litLevel,
  Seg,
  StatusLine,
} from "lcars-ai-composer";
import { crisisRange, levelAt, levelIn, lineOf, shownAt, type FeedCard } from "../lib/feedCard";
import { useOldData } from "../lib/useFeed";
import { Lamp, Stale, type Signal, type Tone } from "./kit";
import { useLcarsFeed } from "./sample";

/** What is said before the first readings have come. */
export const NO_POWER_YET = "Awaiting power data";

/** Spine columns: labels 2.75 M, values 4 M. */
const LABEL_W = "11vh";
const VALUE_W = "16vh";

export const watts = (w: number) => `${Math.round(Math.abs(w))} W`;
export const scaleEnd = (w: number) => (w >= 1000 ? `${(w / 1000).toFixed(1)} kW` : `${w} W`);

/** A load's state: idle at zero, otherwise by how hard it runs. */
function loadTone(card: FeedCard | null, w: number, max: number): Tone {
  if (Math.abs(w) < 1) return "idle";
  return levelIn(card?.lines.load, Math.min(100, (Math.abs(w) / max) * 100));
}
/** A source's state: blue while it supplies power. */
const sourceTone = (w: number): Tone => (Math.abs(w) < 1 ? "idle" : "active");

/** Sensors shown, in order, with their row labels. */
const THERMAL: Array<[match: string, label: string, interior: boolean]> = [
  ["cabin", "Cabin", true],
  ["bedroom", "Bedroom", true],
  ["outdoor", "Outdoor", false],
  ["fridge", "Fridge", false],
  ["freezer", "Freezer", false],
  ["electrical", "Elec bay", true],
  ["tech", "Tech cab", true],
  ["ac rear", "AC rear", false],
];
/** Temperature bars share one scale, 0–120 °F, with a mark at freezing. */
export const TEMP_MAX = 120;
export const TEMP_MARKS = [0, 30, 60, 90, 120];
export const TEMP_FREEZING = (32 / TEMP_MAX) * 100;

/** A reading in per cent and its state. A sensor that says nothing is not at zero. */
const gaugeOf = (card: FeedCard | null, path: string, percent: number | null | undefined, item?: object) =>
  percent == null
    ? { pct: 0, value: "--", state: "idle" as Tone }
    : { pct: percent, value: `${Math.round(percent)}%`, state: levelAt(card, path, percent, item) as Tone };
const batteryGauge = (card: FeedCard | null) => (b: Battery): GaugeSpec => ({
  name: (b.name ?? "").replace(/^Shunt |^Battery /, "").replace(/ Side$/, ""),
  ...gaugeOf(card, "batteries[].soc", b.soc),
  foot: b.voltage != null ? `${b.voltage.toFixed(2)} V` : undefined,
  range: crisisRange(lineOf(card, "batteries[].soc")),
});
const tankGauge = (card: FeedCard | null) => (t: Tank): GaugeSpec => ({
  name: (t.name ?? "").replace(/^Propane | Water$/g, ""),
  ...gaugeOf(card, "tanks[].level", t.level, t),
  range: crisisRange(lineOf(card, "tanks[].level", t)),
});

/** Physical batteries only: the aggregate is the bank row, and SeeLevel
 *  reports a voltage, not a charge. */
const batteriesOf = (data: VictronData) => (data.batteries ?? []).filter((b) => !/aggregate|seelevel/i.test(b.name ?? ""));

/** The trailer's stores as clusters of gauges. `gone`: readings that say
 *  nothing of now, drawn with nothing lit. */
export function storeClusters(data: VictronData, card: FeedCard | null, gone: boolean) {
  const dark = (gauge: GaugeSpec): GaugeSpec => (gone ? { ...gauge, state: "idle", range: undefined } : gauge);
  const tanks = data.tanks ?? [];
  return {
    battery: { name: "Battery", gauges: batteriesOf(data).map(batteryGauge(card)).map(dark) },
    propane: { name: "Propane", gauges: tanks.filter(isFuelTank).map(tankGauge(card)).map(dark) },
    water: { name: "Water", gauges: tanks.filter((t) => !isFuelTank(t)).map(tankGauge(card)).map(dark) },
  };
}

/** The battery bank: its charge, its level and what it is doing. */
export function bankOf(data: VictronData, card: FeedCard | null): { charge: string; tone: Tone; line: string } {
  const batteries = batteriesOf(data);
  const bank = gaugeOf(card, "batteries[].soc", meanCharge(batteries) ?? data.battery_aggregate?.soc);
  const amps = data.battery_aggregate?.current ?? 0;
  const v = batteries.find((b) => b.voltage != null)?.voltage;
  const volts = v != null ? ` · ${v.toFixed(1)} V` : "";
  const line =
    amps > 0.5
      ? `Charging ${amps.toFixed(1)} A${volts}`
      : amps < -0.5
        ? `Discharging ${Math.abs(amps).toFixed(1)} A${volts}`
        : `Standby${volts}`;
  return { charge: bank.value, tone: bank.state, line };
}

interface StatusRow {
  label: string;
  value?: string;
  tone: Tone;
  line: string;
  signal?: Signal;
  lit?: boolean | number;
}
interface FlowRow {
  label: string;
  w: number;
  max: number;
  tone: Tone;
  signal: Signal;
  lit?: boolean | number;
}
interface ThermalRow {
  label: string;
  f: number;
  tone: Tone;
}

/** The DC-DC converters, lit while they run. */
export const chargers = (data: VictronData, gone: boolean) => (data.dcdc ?? []).map((d) => !gone && !(d.state ?? "").toLowerCase().includes("off"));

/** What the power frames say, row by row: what the bank, the shore line and
 *  the charger are doing, each flow of power, and each temperature. */
export function distributionOf(data: VictronData, card: FeedCard | null): { status: StatusRow[]; flow: FlowRow[]; thermal: ThermalRow[] } {
  const bank = bankOf(data, card);

  const mp = data.multiplus;
  const onShore = mp?.on_shore ?? false;
  const acIn = (mp?.ac_in_l1 ?? 0) + (mp?.ac_in_l2 ?? 0);
  const acOut = (mp?.ac_out_l1 ?? 0) + (mp?.ac_out_l2 ?? 0);
  const mpPower = mp?.dc_power ?? 0;
  const charging = mpPower > 0 ? mpPower : 0;
  const inverting = mpPower < 0 ? -mpPower : 0;
  const acMax = onShore ? 6000 : 1500;
  const chargeState = mp?.charge_state || data.system_state || "unknown";
  const chargerFault = /fault|error|alarm/i.test(chargeState);

  // Status rows: label, value, and a status line beside them.
  // A row that is running says what for (signal), and lights.
  const status: StatusRow[] = [
    {
      label: "Bank",
      value: bank.charge,
      tone: bank.tone,
      line: bank.line,
    },
    onShore
      ? {
          label: "Shore",
          value: watts(acIn),
          tone: "active",
          line: mp?.current_limit != null ? `Connected · limit ${mp.current_limit} A` : "Connected",
          // Plugged in to the grid
          signal: "link",
          lit: true,
        }
      : { label: "Shore", tone: "idle", line: "Disconnected" },
    {
      label: "Charger",
      value: charging >= 1 ? watts(charging) : undefined,
      tone: chargerFault ? "alert" : charging >= 1 ? "normal" : "idle",
      line: chargeState,
      // A charge stage is a job the charger runs unasked
      signal: "mission",
      lit: !chargerFault && charging >= 1,
    },
  ];

  // Flow rows: label, value, and a bar against the row's capacity.
  const solar = data.solar ?? [];
  const solarW = solar.reduce((s, x) => s + (x.power ?? 0), 0);
  const solarMax = solar.reduce((s, x) => s + ((x as { max_watts?: number }).max_watts ?? 0), 0) || 800;
  const alt = data.alternator as
    | { output_power?: number | null; output_current?: number | null; output_voltage?: number | null }
    | undefined;
  const altW = alt?.output_power ?? (alt?.output_current ?? 0) * (alt?.output_voltage ?? 0);
  // A load lights brighter the harder it is working; a source, the more it makes.
  const load = (label: string, w: number, max: number) => ({ label, w, max, tone: loadTone(card, w, max), signal: "load" as Signal });
  const source = (label: string, w: number, max: number) => ({ label, w, max, tone: sourceTone(w), signal: "generate" as Signal });
  const flow: FlowRow[] = [
    load("AC out", acOut, acMax),
    load("Inverter", inverting, 3000),
    load("DC load", data.dc_system ?? 0, 2000),
    ...(alt ? [source("Alternator", altW, 1200)] : []),
    source("Solar", solarW, solarMax),
  ].map((r) => ({ ...r, lit: r.tone !== "idle" && litLevel(Math.abs(r.w) / r.max) }));

  // Thermal rows: label, value, and a bar on a shared scale. Freezing
  // inside the trailer needs attention. The refrigerator, the freezer and the
  // outside have lines too, which only the alerts go by so far.
  const temps = (data.temperatures ?? []).filter((t) => t.temperature != null);
  const thermal = THERMAL.flatMap(([match, label, interior]) => {
    const t = temps.find((x) => (x.name ?? "").toLowerCase().includes(match));
    if (!t) return [];
    const f = shownAt(card, "temperatures[].temperature", t.temperature);
    if (f == null) return [];
    return [{ label, f, tone: (interior ? levelAt(card, "temperatures[].temperature", t.temperature, t) : "normal") as Tone }];
  });

  return { status, flow, thermal };
}

interface Half {
  railLead?: ReactNode;
  railEnd?: ReactNode;
  shade?: FrameShade;
  /** Where the readings are read from. */
  feed?: string;
}

/** What both halves draw, and the rows they share. `drawn`: what says nothing
 *  of now is drawn dark, whatever it read. */
function usePair(feed: string) {
  const { data, card, sample } = useLcarsFeed<VictronData>(feed);
  const gone = !!useOldData(feed)?.gone;
  const drawn = (tone: Tone): Tone => (gone ? "idle" : tone);
  if (!data) return { data, card, sample, gone, drawn, rows: frameRows([16]) };
  const readings = distributionOf(data, card);
  return { data, card, sample, gone, drawn, readings, rows: frameRows([readings.status.length, readings.flow.length, readings.thermal.length]) };
}

/** The first half: the stores as gauges. Its arm names the rows of the second,
 *  which stands to the right of it, back to back. */
export function LcarsPairStores({ railLead, railEnd, shade = "a", feed = "victron", foot }: Half & { /** A key in the bottom bar. */ foot?: ReactNode }) {
  const { data, card, sample, gone, drawn, readings, rows } = usePair(feed);
  const top = (
    <>
      {railLead}
      <Seg grow>
        <Caption>Resources</Caption>
      </Seg>
      {railEnd}
    </>
  );
  if (!readings) {
    return (
      <Frame arm="right" shade={shade} about="talk" rows={rows} armWidth={LABEL_W} top={top} bottom={[<KeyStrip key="strip" />, <Fragment key="foot">{foot}</Fragment>, <Seg key="rest" grow />]}>
        <ArmBlock row={rows.at(0)} kind="label" state="idle">
          Bank
        </ArmBlock>
      </Frame>
    );
  }
  const { status, flow, thermal } = readings;
  // The gauge bands share the row clusters' edges.
  const split = thermal.length ? status.length + flow.length : Math.ceil(rows.n / 2);
  const stores = storeClusters(data, card, gone);
  return (
    <Frame
      arm="right"
      shade={shade}
      // Everything here is the trailer's own telemetry
      about="talk"
      rows={rows}
      armWidth={LABEL_W}
      top={top}
      bottom={
        <>
          <KeyStrip />
          {foot}
          <Seg grow>
            {sample && <Caption>Sample data</Caption>}
            <Stale feed={feed} />
          </Seg>
        </>
      }
    >
      <GaugeBand row={rows.span(0, split - 1)} clusters={[stores.battery]} />
      <GaugeBand row={rows.span(split, rows.n - 1)} clusters={[stores.propane, stores.water]} />
      {[...status, ...flow, ...thermal].map((r: { label: string; tone: Tone; signal?: Signal; lit?: boolean | number }, i) => (
        <ArmBlock key={r.label} row={rows.at(i)} kind="label" state={drawn(r.tone)} about={r.signal} lit={!gone && r.lit}>
          {r.label}
        </ArmBlock>
      ))}
    </Frame>
  );
}

/** The second half: each row's figure in the arm, and its words or bar beside it. */
export function LcarsPairReadings({ railLead, railEnd, shade = "b", feed = "victron" }: Half) {
  const { data, gone, drawn, readings, rows } = usePair(feed);
  const top = (
    <>
      {railLead}
      <Seg grow>
        <Caption>Power distribution</Caption>
      </Seg>
      <Seg width="2.2vh" />
      {/* The trailer talking to the dashboard */}
      <Lamp feed={feed} signal="talk" width="6vh" />
      {railEnd}
    </>
  );

  if (!readings) {
    return (
      <Frame arm="left" shade={shade} about="talk" rows={rows} armWidth={VALUE_W} top={top} bottom={<Seg grow />}>
        <div className="lc-b lc-panel lc-rowgrid" style={{ gridRow: rows.span(0, 0) }}>
          <StatusLine state="idle">{NO_POWER_YET}</StatusLine>
        </div>
      </Frame>
    );
  }
  const { status, flow, thermal } = readings;
  const flow0 = status.length;
  const thermal0 = flow0 + flow.length;
  return (
    <Frame
      arm="left"
      shade={shade}
      about="talk"
      rows={rows}
      armWidth={VALUE_W}
      top={top}
      bottom={
        <>
          <Seg grow>
            <Caption>DC-DC</Caption>
            <Dots on={chargers(data, gone)} />
          </Seg>
          <Seg width="6vh" />
        </>
      }
    >
      {status.map(
        (r, i) =>
          r.value != null && (
            <ArmBlock key={r.label} row={rows.at(i)} kind="value" state={drawn(r.tone)} shade={0} about={r.signal} lit={!gone && r.lit}>
              {r.value}
            </ArmBlock>
          ),
      )}
      <div className="lc-b lc-panel lc-rowgrid" style={{ gridRow: rows.span(0, flow0 - 1) }}>
        {status.map((r) => (
          // One row each, so a long reading is drawn smaller, not cut. The key
          // is the reading's shape: a new figure of the same length keeps the
          // size, a shorter one starts from the usual size again.
          <FitLine key={`${r.label} ${r.line.replace(/\d/g, "0")}`} state={drawn(r.tone)}>
            {r.line}
          </FitLine>
        ))}
      </div>

      {flow.map((r, i) => [
        r.tone !== "idle" && (
          <ArmBlock key={`${r.label}-v`} row={rows.at(flow0 + i)} kind="value" state={drawn(r.tone)} shade={1} about={r.signal} lit={!gone && r.lit}>
            {watts(r.w)}
          </ArmBlock>
        ),
        <BarGauge
          key={r.label}
          row={rows.at(flow0 + i)}
          pct={(Math.abs(r.w) / r.max) * 100}
          state={drawn(r.tone)}
          end={scaleEnd(r.max)}
        />,
      ])}

      {thermal.map((r, i) => [
        <ArmBlock key={`${r.label}-v`} row={rows.at(thermal0 + i)} kind="value" state={drawn(r.tone)} shade={2}>
          {r.f}°
        </ArmBlock>,
        <BarGauge
          key={r.label}
          row={rows.at(thermal0 + i)}
          pct={(r.f / TEMP_MAX) * 100}
          state={drawn(r.tone)}
          ticks={12}
          mark={TEMP_FREEZING}
        />,
      ])}
      {thermal.length > 0 && (
        <div className="lc-b lc-hbar-labels" style={{ gridRow: rows.tail }}>
          <span>
            {TEMP_MARKS.map((v) => (
              <span key={v}>{v}</span>
            ))}
          </span>
          <span>°F</span>
        </div>
      )}
    </Frame>
  );
}

export function LcarsPowerPane({ railLead, foot }: Pick<Half, "railLead"> & { foot?: ReactNode }) {
  return (
    <>
      <LcarsPairStores railLead={railLead} foot={foot} />
      <LcarsPairReadings />
    </>
  );
}
