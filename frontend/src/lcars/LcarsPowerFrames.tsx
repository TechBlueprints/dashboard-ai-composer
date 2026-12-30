/**
 * The trailer's power in frames that stand alone, for a screen made of
 * columns (TrailerScreens.tsx). The pair that shares a spine is
 * LcarsPowerPane.tsx, and so is what a reading means and which level it is at.
 *
 *  - Stores: the batteries, the propane and the water. As upright gauges, or
 *    where the frame is wide and low (under way) lying down, one store a row
 *    under the bank's own.
 *  - Power distribution: the pair's rows, with their names on the frame's own
 *    arm.
 *
 * In a row the figure stands in a block beside the name, then the bar.
 */

import { Fragment, type ReactNode } from "react";
import {
  ArmBlock,
  ArmFill,
  ArmStack,
  BarGauge,
  BarLabels,
  Caption,
  Dots,
  FitLine,
  Frame,
  frameRows,
  GaugeBand,
  KeyStrip,
  Row,
  Seg,
  StripValue,
  type GaugeSpec,
} from "lcars-ai-composer";
import type { VictronData } from "../panes/VictronPowerPane";
import { useOldData } from "../lib/useFeed";
import { Lamp, Stale, type Tone } from "./kit";
import { bankOf, chargers, distributionOf, NO_POWER_YET, scaleEnd, storeClusters, TEMP_FREEZING, TEMP_MARKS, TEMP_MAX, watts } from "./LcarsPowerPane";
import { useLcarsFeed } from "./sample";
import "./LcarsPowerFrames.css";

interface Standing {
  arm?: "left" | "right";
  shade?: "a" | "b" | "c";
  /** Pieces of the top bar: a title at its start, the clock at its end. */
  railLead?: ReactNode;
  railEnd?: ReactNode;
  /** Where the readings are read from. */
  feed?: string;
}

/** A row whose name is on the arm: its figure in a block, then a bar or words. */
function FigureRow({ row, figure, state, children }: { row: number; figure?: string; state: Tone; children: ReactNode }) {
  return (
    <div className="lc-b power-row" style={{ gridRow: row }}>
      {/* That a source is running is said by its name, which lights */}
      <span>{figure != null && <StripValue state={state === "active" ? "normal" : state}>{figure}</StripValue>}</span>
      {children}
    </div>
  );
}

/** The words beside a figure. The key is their shape: a new figure of the same
 *  length keeps the size they are drawn at. */
const words = (line: string, state: Tone) => (
  <FitLine key={line.replace(/\d/g, "0")} state={state}>
    {line}
  </FitLine>
);

/** The rows the stores take lying down. */
export const STORES_FLAT = { n: 7, k: 2 };

export function LcarsStoresPane({
  arm = "left",
  shade = "b",
  railLead,
  railEnd,
  rows: n,
  foot,
  feed = "victron",
}: Standing & {
  /** Given, the stores are upright gauges in this many rows. */
  rows?: number;
  /** A key in the bottom bar. */
  foot?: ReactNode;
}) {
  const { data, card, sample } = useLcarsFeed<VictronData>(feed);
  const gone = !!useOldData(feed)?.gone;
  const stores = data && storeClusters(data, card, gone);
  const bank = data && bankOf(data, card);
  // Lying down, a store's row says which of the propane it is: no header does
  const lying = stores && !n ? [stores.propane.gauges.map((g) => ({ ...g, name: `Propane ${g.name}` })), stores.water.gauges] : [];
  const rows = frameRows(n ? [n] : data ? [1, ...lying.map((gauges) => gauges.length)] : [STORES_FLAT.n]);

  const strip = <KeyStrip key="strip" />;
  const said = (
    <Seg key="said" grow>
      {sample && <Caption>Sample data</Caption>}
      <Stale feed={feed} />
    </Seg>
  );
  let from = 1;
  return (
    <Frame
      arm={arm}
      shade={shade}
      // The trailer's own telemetry
      about="talk"
      rows={rows}
      top={
        <>
          {railLead}
          {arm === "right" && <Lamp feed={feed} signal="talk" />}
          <Seg grow>
            <Caption>Resources</Caption>
          </Seg>
          {arm === "left" && <Lamp feed={feed} signal="talk" />}
          {railEnd}
        </>
      }
      // The strip at the open end, a key beside it
      bottom={arm === "right" ? [strip, <Fragment key="foot">{foot}</Fragment>, said] : [said, <Fragment key="foot">{foot}</Fragment>, strip]}
    >
      {!stores || !bank ? (
        <>
          <ArmBlock row={rows.at(0)} kind="label" state="idle">
            Bank
          </ArmBlock>
          <Row row={rows.at(0)}>{words(NO_POWER_YET, "idle")}</Row>
        </>
      ) : n ? (
        <>
          <ArmFill from={2} to={rows.tail + 1} />
          <GaugeBand row={rows.span(0, n - 1)} clusters={[stores.battery, stores.propane, stores.water]} />
        </>
      ) : (
        <>
          <ArmBlock row={rows.at(0)} kind="label" state={gone ? "idle" : bank.tone}>
            Bank
          </ArmBlock>
          <FigureRow row={rows.at(0)} figure={bank.charge} state={gone ? "idle" : bank.tone}>
            {words(bank.line, gone ? "idle" : bank.tone)}
          </FigureRow>
          {lying.map((gauges, kind) => {
            const first = from;
            from += gauges.length;
            return (
              gauges.length > 0 && (
                <Fragment key={kind}>
                  <ArmStack
                    rows={rows}
                    from={first}
                    to={from - 1}
                    data={{ blocks: gauges.map((g, i) => ({ id: String(i), label: g.name, rows: 1, about: "load", state: gone ? "idle" : undefined })) }}
                  />
                  {gauges.map((g, i) => (
                    <FigureRow key={i} row={rows.at(first + i)} figure={g.value} state={g.state as Tone}>
                      <BarGauge row={1} pct={g.pct} state={g.state} mark={limitOf(g)} />
                    </FigureRow>
                  ))}
                </Fragment>
              )
            );
          })}
        </>
      )}
    </Frame>
  );
}

/** Where on its scale a store is in trouble: from an empty tank up to here,
 *  or from here up to a full one. */
const limitOf = ({ range }: GaugeSpec) => range && { at: range.from > 0 ? range.from : range.to, state: "crisis" as const };

export function LcarsDistributionPane({ arm = "left", shade = "a", railLead, railEnd, feed = "victron" }: Standing) {
  const { data, card } = useLcarsFeed<VictronData>(feed);
  const gone = !!useOldData(feed)?.gone;
  const drawn = (tone: Tone): Tone => (gone ? "idle" : tone);
  const { status, flow, thermal } = data ? distributionOf(data, card) : { status: [], flow: [], thermal: [] };
  const rows = frameRows(data ? [status.length, flow.length, thermal.length] : [DISTRIBUTION_ROWS.n]);
  const flow0 = status.length;
  const thermal0 = flow0 + flow.length;
  return (
    <Frame
      arm={arm}
      shade={shade}
      about="talk"
      rows={rows}
      top={
        <>
          {railLead}
          {arm === "right" && <Lamp feed={feed} signal="talk" />}
          <Seg grow>
            <Caption>Power distribution</Caption>
          </Seg>
          {arm === "left" && <Lamp feed={feed} signal="talk" />}
          {railEnd}
        </>
      }
      bottom={
        <Seg grow>
          {data && (
            <>
              <Caption>DC-DC</Caption>
              <Dots on={chargers(data, gone)} />
            </>
          )}
        </Seg>
      }
    >
      {!data && (
        <>
          <ArmBlock row={rows.at(0)} kind="label" state="idle">
            Bank
          </ArmBlock>
          <Row row={rows.at(0)}>{words(NO_POWER_YET, "idle")}</Row>
        </>
      )}
      {[...status, ...flow, ...thermal].map((r: { label: string } & Partial<(typeof status)[number]>, i) => (
        <ArmBlock key={r.label} row={rows.at(i)} kind="label" state={drawn(r.tone ?? "normal")} about={r.signal} lit={!gone && r.lit}>
          {r.label}
        </ArmBlock>
      ))}
      {status.map((r, i) => (
        <FigureRow key={r.label} row={rows.at(i)} figure={r.value} state={drawn(r.tone)}>
          {words(r.line, drawn(r.tone))}
        </FigureRow>
      ))}
      {flow.map((r, i) => (
        <FigureRow key={r.label} row={rows.at(flow0 + i)} figure={r.tone === "idle" ? undefined : watts(r.w)} state={drawn(r.tone)}>
          <BarGauge row={1} pct={(Math.abs(r.w) / r.max) * 100} state={drawn(r.tone)} end={scaleEnd(r.max)} />
        </FigureRow>
      ))}
      {thermal.map((r, i) => (
        <FigureRow key={r.label} row={rows.at(thermal0 + i)} figure={`${r.f}°`} state={drawn(r.tone)}>
          <BarGauge row={1} pct={(r.f / TEMP_MAX) * 100} state={drawn(r.tone)} ticks={12} mark={TEMP_FREEZING} end="" />
        </FigureRow>
      ))}
      {thermal.length > 0 && (
        <div className="lc-b power-row" style={{ gridRow: rows.tail }}>
          <span />
          <BarLabels row={1} marks={TEMP_MARKS} unit="°F" />
        </div>
      )}
    </Frame>
  );
}

/** The rows the power distribution takes with every reading there. */
export const DISTRIBUTION_ROWS = { n: 16, k: 2 };
