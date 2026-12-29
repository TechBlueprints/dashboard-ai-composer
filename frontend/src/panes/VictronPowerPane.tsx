/**
 * Victron power — dense system overview ported from welcome.html's
 * .victron-section (see also dashboards/victron.html). Battery SoC gauges,
 * propane/water tank gauges, AC in/out + DC in/out power tiles, DC-DC
 * converter states, temperatures (°F, like the old UI), and the MultiPlus
 * charge-state badge. Feed: victron.
 */

import { useFeed } from "../lib/useFeed";

export interface Battery {
  name?: string;
  soc?: number | null;
  voltage?: number | null;
  current?: number | null;
  temperature?: number | null;
}

export interface Tank {
  name?: string;
  level?: number | null;
  type?: string;
  warning?: boolean;
}

interface TempSensor {
  name?: string;
  temperature?: number | null;
}

interface Multiplus {
  ac_in_l1?: number | null;
  ac_in_l2?: number | null;
  ac_out_l1?: number | null;
  ac_out_l2?: number | null;
  charge_state?: string;
  dc_power?: number | null;
  current_limit?: number | null;
  on_shore?: boolean;
}

interface Solar {
  name?: string;
  power?: number | null;
  yield_today?: number | null;
  state?: string;
}

interface Dcdc {
  name?: string;
  state?: string;
  input_voltage?: number | null;
  output_voltage?: number | null;
}

export interface VictronData {
  batteries?: Battery[];
  tanks?: Tank[];
  temperatures?: TempSensor[];
  multiplus?: Multiplus;
  solar?: Solar[];
  dcdc?: Dcdc[];
  dc_system?: number | null;
  system_state?: string;
  alternator?: { name?: string; output_power?: number | null; state?: string };
  battery_aggregate?: { soc?: number | null; current?: number | null };
}

/** Power gauges: greener when lower (load headroom). */
export function powerLevelClass(percent: number): string {
  if (percent <= 50) return "level-good";
  if (percent <= 75) return "level-mid";
  return "level-low";
}

/** Storage gauges: waste tanks are good when empty, supply when full. */
export function tankLevelClass(level: number, type: string): string {
  const isWaste = /waste|grey|gray|black|sewage/i.test(type);
  if (isWaste) {
    if (level <= 25) return "level-good";
    if (level <= 75) return "level-mid";
    return "level-low";
  }
  if (level >= 75) return "level-good";
  if (level >= 25) return "level-mid";
  return "level-low";
}

export function tankWarning(level: number, type: string): boolean {
  const isWaste = /waste|grey|gray|black|sewage/i.test(type);
  return isWaste ? level > 75 : level < 15;
}

/** What a gauge draws of a reading in per cent. A sensor that says nothing is not at zero. */
export function percentGauge(percent: number | null | undefined, type: string) {
  if (percent == null) return { pct: 0, value: "--", cls: "", warn: false };
  return {
    pct: percent,
    value: `${Math.round(percent)}%`,
    cls: tankLevelClass(percent, type),
    warn: tankWarning(percent, type),
  };
}

/** The mean charge of the batteries that say one. */
export function meanCharge(batteries: Battery[]): number | null {
  const known = batteries.flatMap((b) => b.soc ?? []);
  return known.length ? known.reduce((sum, soc) => sum + soc, 0) / known.length : null;
}

export function celsiusToF(c: number): number {
  return Math.round((c * 9) / 5 + 32);
}

export const isFuelTank = (t: Tank) => /fuel|lpg|propane|gasoline/i.test(t.type ?? "");

interface GaugeProps {
  label: string;
  pct: number;
  value: string;
  cls: string;
  warn?: boolean;
  overlay?: string;
}

function Gauge({ label, pct, value, cls, warn, overlay }: GaugeProps) {
  const height = Math.max(0, Math.min(100, pct));
  return (
    <div className="v-gauge">
      <div className="v-gauge-label" title={label}>{label}</div>
      <div className="v-gauge-bar">
        <div className={`v-gauge-fill ${cls}`} style={{ height: `${height}%` }} />
        {warn && <div className="v-gauge-warn">⚠️</div>}
        {overlay && <div className="v-gauge-warn">{overlay}</div>}
      </div>
      <div className={`v-gauge-value ${cls}`}>{value}</div>
    </div>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="v-card">
      <div className="v-card-title">{title}</div>
      <div className="v-gauges">{children}</div>
    </div>
  );
}

export function VictronPowerPane() {
  const data = useFeed<VictronData>("victron");

  if (!data) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for Victron…</div>
      </div>
    );
  }

  const batteries = data.batteries ?? [];
  const agg = data.battery_aggregate;
  const fuelTanks = (data.tanks ?? []).filter(isFuelTank);
  const waterTanks = (data.tanks ?? []).filter((t) => !isFuelTank(t));
  const mp = data.multiplus;

  // Power scaling — mirror welcome.html's assumptions.
  const onShore = mp?.on_shore ?? false;
  const currentLimit = mp?.current_limit ?? 50;
  const acMax = onShore ? 12000 : 3000;
  const mpPower = mp?.dc_power ?? 0;
  const dcLoad = data.dc_system ?? 0;
  const altPower = data.alternator?.output_power ?? 0;

  const chargeState = mp?.charge_state || data.system_state || "--";
  const chargeGood = /bulk|absorption|float/i.test(chargeState);

  const acGauge = (label: string, watts: number | null | undefined) => {
    const v = Math.abs(watts ?? 0);
    const pct = Math.min(100, (v / (acMax / 2)) * 100);
    return (
      <Gauge key={label} label={label} pct={pct} value={`${Math.round(v)}W`} cls={powerLevelClass(pct)} />
    );
  };

  // Battery temps first, then the named sensors — all in °F like the old UI.
  const temps: { name: string; f: number }[] = [];
  for (const b of batteries) {
    if (b.temperature != null) {
      temps.push({
        name: `${(b.name ?? "").replace("Shunt ", "").substring(0, 4)} Bat`,
        f: celsiusToF(b.temperature),
      });
    }
  }
  for (const t of data.temperatures ?? []) {
    if (t.temperature != null) {
      temps.push({
        name: (t.name ?? "").replace("Airstream ", "").substring(0, 8),
        f: celsiusToF(t.temperature),
      });
    }
  }

  const aggCurrent = agg?.current ?? 0;
  const avgSoc = meanCharge(batteries);

  return (
    <div className="pane victron-power-pane">
      <div className="vp-main">
        <div className="vp-row vp-row-storage">
          <Card title="🔋 Battery">
            {batteries.map((b, i) => {
              const name = (b.name ?? "").replace("Shunt ", "");
              const sub =
                b.voltage != null
                  ? `${b.voltage.toFixed(1)}V${b.current != null ? ` ${b.current.toFixed(1)}A` : ""}`
                  : "";
              return (
                <div className="v-gauge-wrap" key={`${name}-${i}`}>
                  <Gauge label={name} {...percentGauge(b.soc, "supply")} />
                  {sub && <div className="v-gauge-sub">{sub}</div>}
                </div>
              );
            })}
            {agg && (
              <div className="v-gauge-wrap">
                <Gauge
                  label="Bank"
                  {...percentGauge(avgSoc, "supply")}
                  warn={false}
                  value={`${Math.abs(aggCurrent).toFixed(0)}A`}
                  overlay={aggCurrent > 0 ? "⬆️" : aggCurrent < 0 ? "⬇️" : "⏸️"}
                />
              </div>
            )}
          </Card>
          <Card title="🛢️ Propane">
            {fuelTanks.map((t, i) => (
              <Gauge
                key={`${t.name}-${i}`}
                label={(t.name ?? "").replace("Propane ", "")}
                {...percentGauge(t.level, "supply")}
              />
            ))}
          </Card>
          <Card title="💧 Tanks">
            {waterTanks.map((t, i) => (
              <Gauge
                key={`${t.name}-${i}`}
                label={(t.name ?? "").replace(" Water", "")}
                {...percentGauge(t.level, t.type ?? "")}
              />
            ))}
          </Card>
        </div>
        <div className="vp-row vp-row-power">
          <Card title="🔌 AC In">
            {acGauge("L1", mp?.ac_in_l1)}
            {acGauge("L2", mp?.ac_in_l2)}
          </Card>
          <Card title="💡 AC Out">
            {acGauge("L1", mp?.ac_out_l1)}
            {acGauge("L2", mp?.ac_out_l2)}
          </Card>
          <Card title="🔋 DC In">
            {mpPower > 0 && (
              <Gauge
                label="Shore"
                pct={Math.min(100, (mpPower / (currentLimit * 14)) * 100)}
                value={`${Math.round(mpPower)}W`}
                cls={powerLevelClass(Math.min(100, (mpPower / (currentLimit * 14)) * 100))}
              />
            )}
            {data.alternator && (
              <Gauge
                label="Alt"
                pct={Math.min(100, (altPower / 1200) * 100)}
                value={`${Math.round(altPower)}W`}
                cls={powerLevelClass(Math.min(100, (altPower / 1200) * 100))}
              />
            )}
            {(data.solar ?? []).map((s, i) => {
              const p = s.power ?? 0;
              const pct = Math.min(100, (p / 800) * 100);
              return (
                <Gauge
                  key={`${s.name}-${i}`}
                  label={(s.name ?? "").substring(0, 4)}
                  pct={pct}
                  value={`${Math.round(p)}W`}
                  cls={powerLevelClass(pct)}
                />
              );
            })}
          </Card>
          <Card title="⚡ DC Out">
            <Gauge
              label="Load"
              pct={Math.min(100, (dcLoad / 2000) * 100)}
              value={`${Math.round(dcLoad)}W`}
              cls={powerLevelClass(Math.min(100, (dcLoad / 2000) * 100))}
            />
            {mpPower < 0 && (
              <Gauge
                label="Inv"
                pct={Math.min(100, (Math.abs(mpPower) / 3000) * 100)}
                value={`${Math.round(Math.abs(mpPower))}W`}
                cls={powerLevelClass(Math.min(100, (Math.abs(mpPower) / 3000) * 100))}
              />
            )}
          </Card>
        </div>
      </div>
      <div className="vp-rail">
        <div className="vp-rail-section">
          <div className="vp-rail-title">DC-DC</div>
          {(data.dcdc ?? []).map((d, i) => {
            const isOn = !(d.state ?? "").toLowerCase().includes("off");
            return (
              <div className="vp-dcdc" key={`${d.name}-${i}`}>
                <div className="vp-dcdc-top">
                  <span>{isOn ? "✅" : "⬜"}</span>
                  <span className="vp-dcdc-name">{(d.name ?? "").replace(" Bay", "")}</span>
                </div>
                <div className="vp-dcdc-volts">
                  {(d.input_voltage ?? 0).toFixed(1)}→{(d.output_voltage ?? 0).toFixed(1)}V
                </div>
              </div>
            );
          })}
        </div>
        <div className="vp-rail-section">
          <div className="vp-rail-title">Temps</div>
          <div className="vp-temps">
            {temps.map((t, i) => (
              <div className="vp-temp" key={`${t.name}-${i}`}>
                <span className="vp-temp-name">{t.name}</span>
                <span className="vp-temp-value">{t.f}°</span>
              </div>
            ))}
          </div>
        </div>
        <div className={`vp-charge-state ${chargeGood ? "vp-charge-good" : ""}`}>
          {chargeState}
        </div>
      </div>
      <style>{`
        .victron-power-pane { flex-direction: row; gap: 1vh; }
        .vp-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1vh; }
        .vp-row { display: grid; gap: 0.8vh; flex: 1; min-height: 0; }
        .vp-row-storage { grid-template-columns: repeat(3, 1fr); flex: 1.2; }
        .vp-row-power { grid-template-columns: repeat(4, 1fr); }
        .v-card {
          background: rgba(0, 0, 0, 0.3);
          border: 1px solid var(--panel-border);
          border-radius: 0.8vh;
          padding: 0.8vh;
          display: flex;
          flex-direction: column;
          min-width: 0;
          min-height: 0;
        }
        .v-card-title {
          font-size: 1.5vh; color: var(--text-primary); text-align: center;
          margin-bottom: 0.6vh; font-weight: 500; white-space: nowrap; overflow: hidden;
        }
        .v-gauges {
          display: flex; justify-content: center; gap: 0.6vh;
          align-items: stretch; flex: 1; min-height: 0;
        }
        .v-gauge-wrap { display: flex; flex-direction: column; align-items: center; flex: 1; min-width: 0; min-height: 0; }
        .v-gauge { display: flex; flex-direction: column; align-items: center; flex: 1; min-width: 0; min-height: 0; }
        .v-gauge-wrap .v-gauge { width: 100%; }
        .v-gauge-label {
          font-size: 1.2vh; color: var(--text-secondary); text-align: center;
          margin-bottom: 0.3vh; max-width: 100%; overflow: hidden;
          text-overflow: ellipsis; white-space: nowrap;
        }
        .v-gauge-bar {
          width: 1.9vh; flex: 1; min-height: 4vh;
          background: rgba(0, 0, 0, 0.4);
          border: 1px solid var(--panel-border);
          border-radius: 0.4vh; overflow: hidden; position: relative;
        }
        .v-gauge-fill { position: absolute; bottom: 0; left: 0; right: 0; transition: height 0.5s ease; }
        .v-gauge-fill.level-good { background: linear-gradient(0deg, #22c55e, #4ade80); }
        .v-gauge-fill.level-mid { background: linear-gradient(0deg, #f97316, #fb923c); }
        .v-gauge-fill.level-low { background: linear-gradient(0deg, #ef4444, #f87171); }
        .v-gauge-warn {
          position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%);
          font-size: 1.7vh; text-shadow: 0 0 3px #000;
        }
        .v-gauge-value { font-size: 1.4vh; font-weight: 600; margin-top: 0.3vh; white-space: nowrap; }
        .v-gauge-value.level-good { color: #4ade80; }
        .v-gauge-value.level-mid { color: #fb923c; }
        .v-gauge-value.level-low { color: #f87171; }
        .v-gauge-sub { font-size: 1vh; color: var(--text-secondary); white-space: nowrap; }
        .vp-rail {
          flex: 0 0 16%; min-width: 0; display: flex; flex-direction: column; gap: 0.8vh;
          border-left: 1px solid var(--panel-border); padding-left: 0.8vh; overflow: hidden;
        }
        .vp-rail-title {
          font-size: 1.1vh; color: var(--text-secondary);
          text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 0.3vh;
        }
        .vp-dcdc { padding: 0.35vh 0; border-bottom: 1px solid var(--panel-border); }
        .vp-dcdc:last-child { border-bottom: none; }
        .vp-dcdc-top { display: flex; align-items: center; gap: 0.4vh; font-size: 1.1vh; }
        .vp-dcdc-name { color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .vp-dcdc-volts { color: var(--text-secondary); font-size: 1vh; padding-left: 1.8vh; }
        .vp-temps { display: flex; flex-direction: column; gap: 0.3vh; }
        .vp-temp {
          background: rgba(0, 0, 0, 0.3); border-radius: 0.4vh; padding: 0.3vh 0.6vh;
          display: flex; justify-content: space-between; align-items: center;
        }
        .vp-temp-name { font-size: 1.1vh; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .vp-temp-value { font-size: 1.2vh; font-weight: 600; color: #60a5fa; }
        .vp-charge-state {
          margin-top: auto; padding: 0.7vh; border-radius: 0.5vh; text-align: center;
          font-size: 1.2vh; font-weight: 600; text-transform: uppercase; white-space: nowrap;
          overflow: hidden; text-overflow: ellipsis;
          background: rgba(255, 255, 255, 0.08); color: var(--text-secondary);
        }
        .vp-charge-state.vp-charge-good { background: rgba(34, 197, 94, 0.15); color: #4ade80; }

        /* Short boxes: keep only the battery/propane/tanks gauge row — drop
           the right rail (DC-DC/solar/temps) and the AC/DC power row. */
        @container (max-height: 400px) {
          .victron-power-pane .vp-rail { display: none; }
          .victron-power-pane .vp-row-power { display: none; }
        }
      `}</style>
    </div>
  );
}
