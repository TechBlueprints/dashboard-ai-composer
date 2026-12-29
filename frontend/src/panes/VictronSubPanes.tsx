/**
 * Victron sub-panes — the composite VictronPowerPane decomposed into seven
 * small panes so the layout engine can show/hide them individually based on
 * alerts. Same visual language as the composite: vertical gauges with fill
 * color by level, warning icons, percentage below, emoji section headers.
 *
 * Each pane declares aspect "any" in the catalog and its slot has
 * `container-type: size`, so `@container (aspect-ratio < 1)` blocks reflow
 * the content for tall narrow boxes (gauges wrap, lists stack vertically).
 * Feed: victron.
 */

import type { ReactNode } from "react";
import { useFeed } from "../lib/useFeed";
import { celsiusToF, isFuelTank, meanCharge, percentGauge, powerLevelClass, type VictronData } from "./VictronPowerPane";

/* ------------------------------------------------------------------ */
/* Shared building blocks                                              */
/* ------------------------------------------------------------------ */

interface GaugeProps {
  label: string;
  pct: number;
  value: string;
  cls: string;
  warn?: boolean;
  overlay?: string;
  sub?: string;
}

/** Vertical gauge — same markup/visuals as the composite pane's Gauge. */
function Gauge({ label, pct, value, cls, warn, overlay, sub }: GaugeProps) {
  const height = Math.max(0, Math.min(100, pct));
  return (
    <div className="vsp-gauge-wrap">
      <div className="vsp-gauge">
        <div className="vsp-gauge-label" title={label}>{label}</div>
        <div className="vsp-gauge-bar">
          <div className={`vsp-gauge-fill ${cls}`} style={{ height: `${height}%` }} />
          {warn && <div className="vsp-gauge-warn">⚠️</div>}
          {overlay && <div className="vsp-gauge-warn">{overlay}</div>}
        </div>
        <div className={`vsp-gauge-value ${cls}`}>{value}</div>
      </div>
      {sub && <div className="vsp-gauge-sub">{sub}</div>}
    </div>
  );
}

function Waiting() {
  return (
    <div className="pane">
      <div className="pane-empty">Waiting for power data…</div>
    </div>
  );
}

/** Pane shell: emoji title header + content + shared scoped styles. */
function SubPane({ name, title, children }: { name: string; title: string; children: ReactNode }) {
  return (
    <div className={`pane vsp-pane ${name}`}>
      <div className="vsp-title">{title}</div>
      {children}
      <style>{SHARED_CSS}</style>
    </div>
  );
}

const SHARED_CSS = `
  .vsp-pane { min-height: 0; min-width: 0; }
  .vsp-title {
    flex: 0 0 auto; font-size: 1.5vh; color: var(--text-primary); text-align: center;
    margin-bottom: 0.6vh; font-weight: 500; white-space: nowrap; overflow: hidden;
  }
  .vsp-body { flex: 1; min-height: 0; min-width: 0; display: flex; gap: 0.8vh; }
  .vsp-section { display: flex; flex-direction: column; flex: 1; min-width: 0; min-height: 0; }
  .vsp-section-title {
    flex: 0 0 auto; font-size: 1.2vh; color: var(--text-secondary); text-align: center;
    margin-bottom: 0.4vh; white-space: nowrap; overflow: hidden;
  }
  .vsp-gauges {
    display: flex; justify-content: center; gap: 0.6vh;
    align-items: stretch; flex: 1; min-height: 0; min-width: 0;
  }
  .vsp-gauge-wrap { display: flex; flex-direction: column; align-items: center; flex: 1; min-width: 0; min-height: 0; }
  .vsp-gauge { display: flex; flex-direction: column; align-items: center; flex: 1; width: 100%; min-width: 0; min-height: 0; }
  .vsp-gauge-label {
    font-size: 1.2vh; color: var(--text-secondary); text-align: center;
    margin-bottom: 0.3vh; max-width: 100%; overflow: hidden;
    text-overflow: ellipsis; white-space: nowrap;
  }
  .vsp-gauge-bar {
    width: 1.9vh; flex: 1; min-height: 4vh;
    background: rgba(0, 0, 0, 0.4);
    border: 1px solid var(--panel-border);
    border-radius: 0.4vh; overflow: hidden; position: relative;
  }
  .vsp-gauge-fill { position: absolute; bottom: 0; left: 0; right: 0; transition: height 0.5s ease; }
  .vsp-gauge-fill.level-good { background: linear-gradient(0deg, #22c55e, #4ade80); }
  .vsp-gauge-fill.level-mid { background: linear-gradient(0deg, #f97316, #fb923c); }
  .vsp-gauge-fill.level-low { background: linear-gradient(0deg, #ef4444, #f87171); }
  .vsp-gauge-warn {
    position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%);
    font-size: 1.7vh; text-shadow: 0 0 3px #000;
  }
  .vsp-gauge-value { font-size: 1.4vh; font-weight: 600; margin-top: 0.3vh; white-space: nowrap; }
  .vsp-gauge-value.level-good { color: #4ade80; }
  .vsp-gauge-value.level-mid { color: #fb923c; }
  .vsp-gauge-value.level-low { color: #f87171; }
  .vsp-gauge-sub { font-size: 1vh; color: var(--text-secondary); white-space: nowrap; }
  .vsp-charge {
    flex: 0 0 auto; margin-top: 0.6vh; padding: 0.5vh; border-radius: 0.5vh; text-align: center;
    font-size: 1.2vh; font-weight: 600; text-transform: uppercase; white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis;
    background: rgba(255, 255, 255, 0.08); color: var(--text-secondary);
  }
  .vsp-charge.vsp-charge-good { background: rgba(34, 197, 94, 0.15); color: #4ade80; }
  .vsp-list {
    flex: 1; min-height: 0; min-width: 0; display: flex; flex-wrap: wrap;
    gap: 0.6vh; align-content: center; justify-content: center; overflow: hidden;
  }
  .vsp-dcdc {
    background: rgba(0, 0, 0, 0.3); border: 1px solid var(--panel-border);
    border-radius: 0.5vh; padding: 0.5vh 0.8vh; min-width: 0;
  }
  .vsp-dcdc-top { display: flex; align-items: center; gap: 0.4vh; font-size: 1.3vh; }
  .vsp-dcdc-name { color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .vsp-dcdc-volts { color: var(--text-secondary); font-size: 1.1vh; padding-left: 2vh; white-space: nowrap; }
  .vsp-temp {
    background: rgba(0, 0, 0, 0.3); border-radius: 0.4vh; padding: 0.4vh 0.8vh;
    display: flex; justify-content: space-between; align-items: center; gap: 0.8vh; min-width: 0;
  }
  .vsp-temp-name { font-size: 1.2vh; color: var(--text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .vsp-temp-value { font-size: 1.3vh; font-weight: 600; color: #60a5fa; }

  /* Tall narrow slot: stack sections, wrap gauges into rows, lists go vertical. */
  @container (aspect-ratio < 1) {
    .vsp-body { flex-direction: column; }
    .vsp-gauges { flex-wrap: wrap; align-content: stretch; }
    .vsp-gauges > * { flex: 1 1 35%; }
    .vsp-list {
      flex-direction: column; flex-wrap: nowrap;
      align-content: stretch; align-items: stretch; justify-content: space-evenly;
    }
  }
`;

/* ------------------------------------------------------------------ */
/* 1. Battery                                                          */
/* ------------------------------------------------------------------ */

export function VictronBatteryPane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  const batteries = data.batteries ?? [];
  const agg = data.battery_aggregate;
  const aggCurrent = agg?.current ?? 0;
  const avgSoc = meanCharge(batteries);

  const chargeState = data.multiplus?.charge_state || data.system_state || "--";
  const chargeGood = /bulk|absorption|float/i.test(chargeState);

  return (
    <SubPane name="victron-battery-pane" title="🔋 Battery">
      <div className="vsp-gauges">
        {batteries.map((b, i) => {
          const name = (b.name ?? "").replace("Shunt ", "");
          const sub =
            b.voltage != null
              ? `${b.voltage.toFixed(1)}V${b.current != null ? ` ${b.current.toFixed(1)}A` : ""}`
              : "";
          return (
            <Gauge
              key={`${name}-${i}`}
              label={name}
              {...percentGauge(b.soc, "supply")}
              sub={sub || undefined}
            />
          );
        })}
        {agg && (
          <Gauge
            label="Bank"
            {...percentGauge(avgSoc, "supply")}
            warn={false}
            value={`${Math.abs(aggCurrent).toFixed(0)}A`}
            overlay={aggCurrent > 0 ? "⬆️" : aggCurrent < 0 ? "⬇️" : "⏸️"}
          />
        )}
      </div>
      <div className={`vsp-charge ${chargeGood ? "vsp-charge-good" : ""}`}>{chargeState}</div>
    </SubPane>
  );
}

/* ------------------------------------------------------------------ */
/* 2. Propane                                                          */
/* ------------------------------------------------------------------ */

export function VictronPropanePane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  const fuelTanks = (data.tanks ?? []).filter(isFuelTank);

  return (
    <SubPane name="victron-propane-pane" title="🛢️ Propane">
      <div className="vsp-gauges">
        {fuelTanks.map((t, i) => (
          <Gauge
            key={`${t.name}-${i}`}
            label={(t.name ?? "").replace("Propane ", "")}
            {...percentGauge(t.level, "supply")}
          />
        ))}
      </div>
    </SubPane>
  );
}

/* ------------------------------------------------------------------ */
/* 3. Water tanks                                                      */
/* ------------------------------------------------------------------ */

export function VictronWaterPane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  // Fresh: green when full, orange/red as it empties. Toilet/wash: waste
  // semantics — orange/red as they FILL (tankLevelClass keys off the type).
  const waterTanks = (data.tanks ?? []).filter((t) => !isFuelTank(t));

  return (
    <SubPane name="victron-water-pane" title="💧 Tanks">
      <div className="vsp-gauges">
        {waterTanks.map((t, i) => (
          <Gauge
            key={`${t.name}-${i}`}
            label={(t.name ?? "").replace(" Water", "")}
            {...percentGauge(t.level, t.type ?? "")}
          />
        ))}
      </div>
    </SubPane>
  );
}

/* ------------------------------------------------------------------ */
/* 4. AC power (in + out)                                              */
/* ------------------------------------------------------------------ */

export function VictronAcPane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  const mp = data.multiplus;
  const onShore = mp?.on_shore ?? false;
  const acMax = onShore ? 12000 : 3000;

  const acGauge = (label: string, watts: number | null | undefined) => {
    const v = Math.abs(watts ?? 0);
    const pct = Math.min(100, (v / (acMax / 2)) * 100);
    return (
      <Gauge key={label} label={label} pct={pct} value={`${Math.round(v)}W`} cls={powerLevelClass(pct)} />
    );
  };

  return (
    <SubPane name="victron-ac-pane" title="⚡ AC Power">
      <div className="vsp-body">
        <div className="vsp-section">
          <div className="vsp-section-title">🔌 AC In</div>
          <div className="vsp-gauges">
            {acGauge("L1", mp?.ac_in_l1)}
            {acGauge("L2", mp?.ac_in_l2)}
          </div>
        </div>
        <div className="vsp-section">
          <div className="vsp-section-title">💡 AC Out</div>
          <div className="vsp-gauges">
            {acGauge("L1", mp?.ac_out_l1)}
            {acGauge("L2", mp?.ac_out_l2)}
          </div>
        </div>
      </div>
    </SubPane>
  );
}

/* ------------------------------------------------------------------ */
/* 5. DC power (in sources + out loads)                                */
/* ------------------------------------------------------------------ */

export function VictronDcPane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  const mp = data.multiplus;
  const currentLimit = mp?.current_limit ?? 50;
  const mpPower = mp?.dc_power ?? 0;
  const dcLoad = data.dc_system ?? 0;
  const altPower = data.alternator?.output_power ?? 0;

  const shorePct = Math.min(100, (mpPower / (currentLimit * 14)) * 100);
  const altPct = Math.min(100, (altPower / 1200) * 100);
  const loadPct = Math.min(100, (dcLoad / 2000) * 100);
  const invPct = Math.min(100, (Math.abs(mpPower) / 3000) * 100);

  return (
    <SubPane name="victron-dc-pane" title="🔋 DC Power">
      <div className="vsp-body">
        <div className="vsp-section">
          <div className="vsp-section-title">🔋 DC In</div>
          <div className="vsp-gauges">
            {mpPower > 0 && (
              <Gauge
                label="Shore"
                pct={shorePct}
                value={`${Math.round(mpPower)}W`}
                cls={powerLevelClass(shorePct)}
              />
            )}
            {data.alternator && (
              <Gauge label="Alt" pct={altPct} value={`${Math.round(altPower)}W`} cls={powerLevelClass(altPct)} />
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
          </div>
        </div>
        <div className="vsp-section">
          <div className="vsp-section-title">⚡ DC Out</div>
          <div className="vsp-gauges">
            <Gauge label="Load" pct={loadPct} value={`${Math.round(dcLoad)}W`} cls={powerLevelClass(loadPct)} />
            {mpPower < 0 && (
              <Gauge
                label="Inv"
                pct={invPct}
                value={`${Math.round(Math.abs(mpPower))}W`}
                cls={powerLevelClass(invPct)}
              />
            )}
          </div>
        </div>
      </div>
    </SubPane>
  );
}

/* ------------------------------------------------------------------ */
/* 6. DC-DC converters                                                 */
/* ------------------------------------------------------------------ */

export function VictronDcdcPane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  return (
    <SubPane name="victron-dcdc-pane" title="☀️ DC-DC">
      <div className="vsp-list">
        {(data.dcdc ?? []).map((d, i) => {
          const isOn = !(d.state ?? "").toLowerCase().includes("off");
          return (
            <div className="vsp-dcdc" key={`${d.name}-${i}`}>
              <div className="vsp-dcdc-top">
                <span>{isOn ? "✅" : "⬜"}</span>
                <span className="vsp-dcdc-name">{(d.name ?? "").replace(" Bay", "")}</span>
              </div>
              <div className="vsp-dcdc-volts">
                {(d.input_voltage ?? 0).toFixed(1)}→{(d.output_voltage ?? 0).toFixed(1)}V
              </div>
            </div>
          );
        })}
      </div>
    </SubPane>
  );
}

/* ------------------------------------------------------------------ */
/* 7. Temperatures                                                     */
/* ------------------------------------------------------------------ */

export function VictronTempsPane() {
  const data = useFeed<VictronData>("victron");
  if (!data) return <Waiting />;

  // Battery temps first, then the named sensors — all in °F like the old UI.
  const temps: { name: string; f: number }[] = [];
  for (const b of data.batteries ?? []) {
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

  return (
    <SubPane name="victron-temps-pane" title="🌡️ Temps">
      <div className="vsp-list">
        {temps.map((t, i) => (
          <div className="vsp-temp" key={`${t.name}-${i}`}>
            <span className="vsp-temp-name">{t.name}</span>
            <span className="vsp-temp-value">{t.f}°</span>
          </div>
        ))}
      </div>
    </SubPane>
  );
}
