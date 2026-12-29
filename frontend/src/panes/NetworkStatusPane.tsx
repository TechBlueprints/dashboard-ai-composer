/**
 * Network status — Peplink router summary ported from welcome.html's
 * .network-section: SpeedFusion VPN indicator, WAN links grouped into
 * Active / Standby / Down with signal bars, and the client-device count.
 * Feed: peplink ({wan: {"1": {...}, order: [...]}, speedfusion, clients}).
 */

import { useFeed } from "../lib/useFeed";

export interface WanLink {
  name?: string;
  enable?: boolean;
  statusLed?: string;
  message?: string;
  type?: string;
  wifi?: { signal?: { level?: number } };
  cellular?: { signalLevel?: number };
}

export interface PeplinkData {
  wan?: { order?: Array<number | string> } & Record<string, unknown>;
  speedfusion?: { status?: string; name?: string };
  clients?: number;
}

/** Legacy shortenName(): compact WAN names for the small pane. */
export function shortenName(name: string): string {
  return name
    .replace("Wi-Fi WAN on ", "")
    .replace(" Shared", "")
    .replace(" Dedicated", " Ded")
    .replace("Cellular ", "Cell ")
    .replace("GHz", "G")
    .replace("Exterior - ", "");
}

export function signalLevel(wan: WanLink): number | null {
  return wan.wifi?.signal?.level ?? wan.cellular?.signalLevel ?? null;
}

/** The router's links in use, held ready and not up, each in the router's
 *  order; not those that are switched off. */
export function linksOf(wan: NonNullable<PeplinkData["wan"]>) {
  const active: WanLink[] = [];
  const standby: WanLink[] = [];
  const down: WanLink[] = [];
  for (const id of wan.order ?? []) {
    const w = wan[String(id)] as WanLink | undefined;
    if (!w || !w.enable) continue; // skip disabled
    // Skip Synergy-managed WANs (legacy behavior)
    if (w.type === "wovlan" || w.name?.toLowerCase().includes("synergy")) continue;
    if (w.statusLed === "green") active.push(w);
    else if (w.statusLed === "yellow") standby.push(w);
    else if (w.statusLed === "red" || w.statusLed === "empty") down.push(w);
  }
  return { active, standby, down };
}

function SignalBars({ level }: { level: number }) {
  return (
    <span className="ns-signal">
      {[1, 2, 3, 4, 5].map((i) => (
        <span
          key={i}
          className={`ns-bar${i <= level ? " ns-bar-filled" : ""}`}
          style={{ height: `${i * 20}%` }}
        />
      ))}
    </span>
  );
}

function LinkGroup({
  label,
  links,
  kind,
  max,
}: {
  label: string;
  links: WanLink[];
  kind: "active" | "standby" | "down";
  max: number;
}) {
  if (links.length === 0) return null;
  return (
    <div className="ns-group">
      <div className="ns-group-label">{label}</div>
      <div className="ns-tags">
        {links.slice(0, max).map((w, i) => {
          const level = kind === "down" ? null : signalLevel(w);
          return (
            <span className={`ns-tag ns-${kind}`} key={w.name ?? i}>
              {level != null && <SignalBars level={level} />}
              {shortenName(w.name ?? "WAN")}
            </span>
          );
        })}
      </div>
    </div>
  );
}

export function NetworkStatusPane() {
  const peplink = useFeed<PeplinkData>("peplink");
  // Only rendered when the LLM path is down: POIs then show without
  // descriptions and nothing else on screen says why.
  const llm = useFeed<{ state?: string; detail?: string }>("llm-status");
  const llmDown = !!llm?.state && llm.state !== "ok";

  if (!peplink?.wan) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for network…</div>
      </div>
    );
  }

  const { active, standby, down } = linksOf(peplink.wan);

  const sfConnected = peplink.speedfusion?.status === "CONNECTED";

  return (
    <div className="pane network-status-pane">
      <div className="pane-title">Network</div>
      <div className="ns-body">
        <div className="ns-sf">
          <span className={`ns-dot${sfConnected ? "" : " ns-dot-down"}`} />
          <span className="ns-sf-label">SpeedFusion VPN</span>
          <span
            className="ns-sf-state"
            style={{ color: sfConnected ? "var(--good)" : "var(--bad)" }}
          >
            {sfConnected ? "Connected" : "Down"}
          </span>
        </div>
        {llmDown && (
          <div className="ns-sf">
            <span className="ns-dot ns-dot-down" />
            <span className="ns-sf-state" style={{ color: "var(--bad)" }}>
              {llm?.state === "unreachable" ? "AI unreachable" : "AI model offline"}
            </span>
          </div>
        )}
        <div className="ns-groups">
          <LinkGroup label="Active" links={active} kind="active" max={4} />
          <LinkGroup label="Standby" links={standby} kind="standby" max={3} />
          <LinkGroup label="Down" links={down} kind="down" max={3} />
        </div>
        <div className="ns-clients">
          <span className="ns-clients-num">{peplink.clients ?? "-"}</span>
          <span className="ns-clients-label">devices</span>
        </div>
      </div>
      <style>{`
        .network-status-pane { gap: 0.8vh; }
        /* Wide boxes (default): VPN | link groups | device count in a row. */
        .ns-body {
          flex: 1; min-height: 0;
          display: flex; flex-direction: row;
          align-items: center; gap: 2vh;
        }
        .ns-sf { display: flex; align-items: center; gap: 0.9vh; font-size: 1.9vh;
                 flex-shrink: 0; }
        .ns-dot { width: 1.3vh; height: 1.3vh; border-radius: 50%;
                  background: var(--good); box-shadow: 0 0 0.8vh var(--good); }
        .ns-dot-down { background: var(--bad); box-shadow: 0 0 0.8vh var(--bad); }
        .ns-sf-label { font-weight: 500; }
        .ns-sf-state { font-size: 1.7vh; font-weight: 600; }
        .ns-groups { flex: 1; min-width: 0; min-height: 0; overflow: hidden;
                     display: flex; flex-direction: row; align-items: center;
                     gap: 2vh; }
        .ns-group-label { font-size: 1.3vh; text-transform: uppercase;
                          letter-spacing: 0.12em; color: var(--text-secondary);
                          margin-bottom: 0.3vh; }
        .ns-tags { display: flex; flex-wrap: wrap; gap: 0.6vh; }
        .ns-tag { display: inline-flex; align-items: center; gap: 0.6vh;
                  font-size: 1.6vh; padding: 0.35vh 1vh; border-radius: 999px;
                  border: 1px solid var(--panel-border); white-space: nowrap; }
        .ns-active { background: rgba(44, 182, 125, 0.18); color: var(--good);
                     border-color: rgba(44, 182, 125, 0.4); }
        .ns-standby { background: rgba(255, 137, 6, 0.15); color: var(--warn);
                      border-color: rgba(255, 137, 6, 0.35); }
        .ns-down { background: rgba(233, 69, 96, 0.15); color: var(--bad);
                   border-color: rgba(233, 69, 96, 0.35); }
        .ns-signal { display: inline-flex; align-items: flex-end; gap: 0.15vh;
                     height: 1.4vh; }
        .ns-bar { width: 0.35vh; background: rgba(255, 255, 255, 0.25);
                  border-radius: 1px; }
        .ns-bar-filled { background: currentColor; }
        .ns-clients { display: flex; align-items: baseline; gap: 0.7vh;
                      flex-shrink: 0; margin-left: auto; }
        .ns-clients-num { font-size: 2.8vh; font-weight: 600; color: var(--accent); }
        .ns-clients-label { font-size: 1.6vh; color: var(--text-secondary); }
        /* Tall boxes: stack the sections vertically. */
        @container (aspect-ratio < 1) {
          .ns-body { flex-direction: column; align-items: stretch; gap: 0.8vh; }
          .ns-sf-state { margin-left: auto; }
          .ns-groups { flex-direction: column; align-items: stretch; gap: 0.7vh; }
          .ns-clients { margin-left: 0; }
        }
      `}</style>
    </div>
  );
}
