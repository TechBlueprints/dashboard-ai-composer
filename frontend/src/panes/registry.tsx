/**
 * Pane registry — maps catalog pane names to React components.
 *
 * Every name in catalog.json must appear here (test enforced). PaneHost
 * wraps each pane in an error boundary so one broken pane degrades to a
 * placeholder instead of killing the whole dashboard.
 *
 * A deployment's own panes are not listed here: they come from
 * ../deployment/<name>.panes.tsx (see ../deployment/README.md) and are added
 * below, never in place of a pane of this tree.
 */

import { Component, type ComponentType, type ReactNode } from "react";
import { useZoom } from "../layout/zoom";

import { WelcomePane } from "./WelcomePane";
import { ClockPane } from "./ClockPane";
import { WeatherCurrentPane } from "./WeatherCurrentPane";
import { ForecastPane } from "./ForecastPane";
import { MapPane } from "./MapPane";
import { MapExplorerPane } from "./MapExplorerPane";
import { PoiSpotlightPane } from "./PoiSpotlightPane";
import { NetworkStatusPane } from "./NetworkStatusPane";
import { PhotoCarouselPane } from "./PhotoCarouselPane";
import { AirstreamBannerPane } from "./AirstreamBannerPane";
import { VictronPowerPane } from "./VictronPowerPane";
import {
  VictronBatteryPane,
  VictronPropanePane,
  VictronWaterPane,
  VictronAcPane,
  VictronDcPane,
  VictronDcdcPane,
  VictronTempsPane,
} from "./VictronSubPanes";
import { ActivitiesGridPane } from "./ActivitiesGridPane";
import { MotionSpeedPane } from "./MotionSpeedPane";
import { CanvasGradesPane } from "./CanvasGradesPane";
import { SchoolCalendarPane } from "./SchoolCalendarPane";
import { CameraWallPane } from "./CameraWallPane";
import { AgendaPane } from "./AgendaPane";
import { OldReadings } from "./OldReadings";

export const PANE_REGISTRY: Record<string, ComponentType> = {
  welcome: WelcomePane,
  clock: ClockPane,
  "weather-current": WeatherCurrentPane,
  forecast: ForecastPane,
  map: MapPane,
  "map-explorer": MapExplorerPane,
  "poi-spotlight": PoiSpotlightPane,
  "network-status": NetworkStatusPane,
  "photo-carousel": PhotoCarouselPane,
  "airstream-banner": AirstreamBannerPane,
  "victron-power": VictronPowerPane,
  "victron-battery": VictronBatteryPane,
  "victron-propane": VictronPropanePane,
  "victron-water": VictronWaterPane,
  "victron-ac": VictronAcPane,
  "victron-dc": VictronDcPane,
  "victron-dcdc": VictronDcdcPane,
  "victron-temps": VictronTempsPane,
  "activities-grid": ActivitiesGridPane,
  "motion-speed": MotionSpeedPane,
  "canvas-grades": CanvasGradesPane,
  "school-calendar": SchoolCalendarPane,
  "camera-wall": CameraWallPane,
  agenda: AgendaPane,
};

/** Adds the panes of each file, in name order; a name already taken is refused. */
export function addDeploymentPanes(
  registry: Record<string, ComponentType>,
  files: Record<string, Record<string, ComponentType> | undefined>,
): string[] {
  const refusals: string[] = [];
  for (const path of Object.keys(files).sort()) {
    for (const [name, pane] of Object.entries(files[path] ?? {})) {
      if (name in registry) refusals.push(`${path.split("/").pop()}: pane "${name}" is already registered`);
      else registry[name] = pane;
    }
  }
  return refusals;
}

for (const refusal of addDeploymentPanes(
  PANE_REGISTRY,
  import.meta.glob<Record<string, ComponentType>>("../deployment/*.panes.tsx", { eager: true, import: "panes" }),
)) {
  console.error(`pane registry: ${refusal}`);
}

export class PaneErrorBoundary extends Component<
  { name: string; children: ReactNode; instead?: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  retry: number | undefined;

  componentDidCatch(error: unknown) {
    console.error(`Pane "${this.props.name}" crashed:`, error);
    this.retry = window.setTimeout(() => this.setState({ failed: false }), 60_000);
  }

  componentWillUnmount() {
    window.clearTimeout(this.retry);
  }

  render() {
    if (this.state.failed) {
      return this.props.instead ?? <div className="pane pane-error">{this.props.name} unavailable</div>;
    }
    return this.props.children;
  }
}

export function PaneHost({ name }: { name: string }) {
  const zoom = useZoom();
  const PaneComponent = PANE_REGISTRY[name];
  if (!PaneComponent) {
    return <div className="pane pane-error">Unknown pane: {name}</div>;
  }
  // Tap the pane to zoom it to fullscreen; tap again to restore.
  // stopPropagation so a tap on a pane inside a group doesn't also reach
  // the layout's swipe/other handlers.
  const onClick = zoom
    ? (e: React.MouseEvent) => {
        e.stopPropagation();
        zoom.toggle(name);
      }
    : undefined;
  return (
    <div className="pane-zoom-target" onClick={onClick}>
      <PaneErrorBoundary name={name}>
        <PaneComponent />
        <OldReadings pane={name} />
      </PaneErrorBoundary>
    </div>
  );
}
