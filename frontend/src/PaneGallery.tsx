/**
 * Pane gallery — dev harness for evaluating a pane at controlled box sizes.
 *
 *   /?pane=welcome            one pane at four reference boxes
 *   /?pane=welcome&boxes=900x300,400x400   custom boxes
 *
 * Live feed data flows in through the normal manifest poller, so what you
 * see is exactly what the kiosk would render at that box size. Each box is
 * a CSS container (same as a real layout slot).
 */

import { PANE_REGISTRY, PaneHost } from "./panes/registry";

const DEFAULT_BOXES: Array<[number, number, string]> = [
  [900, 280, "wide strip (3.2:1)"],
  [440, 420, "square-ish"],
  [300, 560, "tall (1:1.9)"],
  [1000, 620, "large (1.6:1)"],
];

export function parseGalleryParam(): string | null {
  return new URLSearchParams(window.location.search).get("pane");
}

export function PaneGallery({ pane }: { pane: string }) {
  const boxesParam = new URLSearchParams(window.location.search).get("boxes");
  const boxes: Array<[number, number, string]> = boxesParam
    ? boxesParam.split(",").map((spec) => {
        const [w, h] = spec.split("x").map(Number);
        return [w || 400, h || 400, `${w}x${h}`];
      })
    : DEFAULT_BOXES;

  // "all" renders every registered pane (audit mode)
  const panes = pane === "all" ? Object.keys(PANE_REGISTRY) : [pane];

  return (
    <div className="pane-gallery">
      <div className="pg-title">
        pane gallery: <strong>{pane}</strong>
      </div>
      {panes.map((name) => (
        <div key={name} className="pg-pane" data-gallery-pane={name}>
          {panes.length > 1 && <div className="pg-pane-name">{name}</div>}
          <div className="pg-boxes">
            {boxes.map(([w, h, label], i) => (
              <div key={i} className="pg-cell">
                <div className="pg-label">
                  {label} — {w}×{h}
                </div>
                <div
                  className="pg-box packed-slot"
                  data-gallery-box={label}
                  style={{ position: "relative", width: w, height: h }}
                >
                  <PaneHost name={name} />
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
      <style>{`
        .pane-gallery {
          height: 100%;
          overflow: auto;
          padding: 16px;
        }
        .pg-title {
          font-size: 14px;
          color: var(--text-secondary);
          margin-bottom: 12px;
        }
        .pg-boxes {
          display: flex;
          flex-wrap: wrap;
          gap: 24px;
          align-items: flex-start;
        }
        .pg-label {
          font-size: 11px;
          color: var(--text-secondary);
          margin-bottom: 4px;
          font-family: monospace;
        }
        .pg-box {
          outline: 1px dashed rgba(255, 255, 255, 0.25);
        }
        .pg-pane { margin-bottom: 32px; }
        .pg-pane-name {
          font-size: 16px; font-weight: 600; color: var(--text-primary);
          margin-bottom: 8px; font-family: monospace;
        }
      `}</style>
    </div>
  );
}
