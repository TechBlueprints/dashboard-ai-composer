/**
 * LCARS as a look (looks/index.ts): the entry the page finds it by. A
 * layout state asks for it with "screen": "lcars", and /?mock=lcars draws
 * it on any dashboard. Everything else of LCARS is in this folder, and is
 * loaded only when its screen, its message frame or a screen asked for is first shown, so a
 * dashboard that never shows it does not load its styles and its font.
 *
 * Its settings in a layout's theme: "lcars" (the colours, one of
 * LCARS_THEMES), "lcarsUntil" (their last day) and "lcarsMap" (whose live
 * map its screens draw, LiveMap.tsx).
 */

import { lazy, Suspense } from "react";
import type { Look, LookMessageProps, LookScreenProps } from "../looks";
import type { LcarsMap } from "./LiveMap";
import { LCARS_THEMES } from "./themes";

const LcarsMock = lazy(() => import("./LcarsMock").then((m) => ({ default: m.LcarsMock })));
const frame = () => import("./MessageFrame");
const Frame = lazy(() => frame().then((m) => ({ default: m.MessageFrame })));
const Asked = lazy(() => import("./asked/AskedScreen").then((m) => ({ default: m.AskedScreen })));
const AskedMaker = lazy(() => import("./asked/AskedMaker").then((m) => ({ default: m.AskedMaker })));

const known = (theme: string | undefined) => LCARS_THEMES.find((name) => name === theme);

function Screen({ display, state, turns, onShow, theme, settings }: LookScreenProps) {
  return (
    <Suspense fallback={null}>
      <LcarsMock display={display} state={state} turns={turns} onShow={onShow} theme={known(theme)} map={settings.lcarsMap as LcarsMap | undefined} />
    </Suspense>
  );
}

function MessageFrame({ theme, ...rest }: LookMessageProps) {
  return <Frame {...rest} theme={known(theme)} />;
}

export const looks: Record<string, Look> = {
  lcars: { themes: LCARS_THEMES, Screen, MessageFrame, preloadMessage: frame, Asked, AskedMaker },
};
