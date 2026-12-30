/**
 * App shell: starts the manifest poller, picks the layout feed matching the
 * display's form factor, and hands the layout document to the LayoutEngine.
 *
 * ?layout=static|llm on the app URL asks the server to respool this
 * display's layout from that backend — the app resolves the form factor
 * from its own window shape, so the URL never needs to name it. static is
 * pinned server-side until requested otherwise.
 */

import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ComponentType } from "react";
import { LayoutEngine, useLookTheme } from "./layout/LayoutEngine";
import type { LayoutDocument } from "./layout/types";
import { manifestPoller } from "./lib/manifest";
import { useFeedEnvelope } from "./lib/useFeed";
import { useFormFactor } from "./lib/formFactor";
import { useAskedScreen } from "./lib/useAskedScreen";
import { AskedNotice } from "./AskedNotice";
import { PaneErrorBoundary } from "./panes/registry";
import { ScreenMessage } from "./ScreenMessage";
import { askedLook, LOOKS, wholeDisplayLook } from "./looks";
import { PaneGallery, parseGalleryParam } from "./PaneGallery";

// /?mock=<look> draws that look's screen on any dashboard
const MOCK_LOOK = LOOKS[new URLSearchParams(window.location.search).get("mock") ?? ""];

// Pages a deployment brings: /?mock=<name> draws the page of that name from
// a deployment/*.pages.tsx file (deployment/README.md), loaded only when
// asked for
type PageLoader = () => Promise<ComponentType>;
const DEPLOYMENT_PAGES: Record<string, PageLoader> = Object.assign(
  Object.create(null) as Record<string, PageLoader>, // no inherited names
  ...Object.values(
    import.meta.glob<Record<string, PageLoader>>("./deployment/*.pages.tsx", {
      eager: true,
      import: "pages",
    }),
  ),
);
const MOCK_PAGE =
  DEPLOYMENT_PAGES[new URLSearchParams(window.location.search).get("mock") ?? ""];
const DeploymentPage = MOCK_PAGE
  ? lazy(() => MOCK_PAGE().then((page) => ({ default: page })))
  : null;

function useLayoutSourceParam(
  formFactor: string,
  currentProvider: string | undefined,
) {
  const requested = useRef(false);
  useEffect(() => {
    if (requested.current || currentProvider === undefined) return;
    const param = new URLSearchParams(window.location.search).get("layout");
    if (param !== "static" && param !== "llm") return;
    if (currentProvider.startsWith(param)) return; // already that backend
    requested.current = true;
    void fetch(`/api/refresh?feed=layout.${formFactor}&source=${param}`, {
      method: "POST",
      headers: { "X-Dashboard-Action": "refresh" },
    }).catch(() => {
      requested.current = false; // transient failure: allow a retry
    });
  }, [formFactor, currentProvider]);
}

/** The document with only the states for this browser's display (?display=2 is
 *  the second one). A layout with nothing for it shows its main states. */
export function forDisplay(doc: LayoutDocument, display: number): LayoutDocument {
  const pick = (n: number) =>
    Object.entries(doc.states).filter(([, s]) => (s.display ?? 1) === n);
  const states = pick(display);
  return {
    ...doc,
    states: Object.fromEntries(states.length > 0 ? states : pick(1)),
  };
}

const DISPLAY =
  Number(new URLSearchParams(window.location.search).get("display")) || 1;

export default function App() {
  const formFactor = useFormFactor();
  const envelope = useFeedEnvelope<LayoutDocument>(`layout.${formFactor}`);
  // Ignore stale non-v2 documents (e.g. old cached envelopes in
  // localStorage) — render loading until a current layout arrives.
  const doc = envelope?.data?.schema === "layout/v2" ? envelope.data : null;
  const layout = useMemo(() => doc && forDisplay(doc, DISPLAY), [doc]);
  const messageLook = wholeDisplayLook(layout);
  const messageColours = useLookTheme(doc?.theme, messageLook);
  // A screen somebody asked for in a sentence (lib/askedScreen.ts)
  const drawnBy = askedLook(messageLook);
  const askedColours = useLookTheme(doc?.theme, drawnBy);
  const here = useAskedScreen(DISPLAY);
  const [offline, setOffline] = useState(false);

  useLayoutSourceParam(
    formFactor,
    envelope ? String(envelope.source?.provider ?? "") : undefined,
  );

  useEffect(() => {
    manifestPoller.start();
    const unsub = manifestPoller.onOfflineChange(setOffline);
    return () => {
      unsub();
      manifestPoller.stop();
    };
  }, []);

  if (DeploymentPage) {
    return (
      <div className="app">
        <Suspense fallback={null}>
          <DeploymentPage />
        </Suspense>
      </div>
    );
  }

  // Dev harness: /?mock=<look> (/?mock=lcars) renders that look's screen on
  // any dashboard (a layout state asks for it with "screen": "<look>");
  // with &display=2, the second display's
  if (MOCK_LOOK) {
    return (
      <div className="app">
        <MOCK_LOOK.Screen display={DISPLAY} settings={{}} />
        <ScreenMessage display={DISPLAY} look={new URLSearchParams(window.location.search).get("mock") ?? undefined} />
      </div>
    );
  }

  // Dev harness: /?pane=<name> renders one pane at reference box sizes
  const galleryPane = parseGalleryParam();
  if (galleryPane) {
    return (
      <div className="app">
        <PaneGallery pane={galleryPane} />
      </div>
    );
  }

  const { asked, place, makes, end } = here ?? {};
  const { Asked, AskedMaker } = (drawnBy && LOOKS[drawnBy]) || {};
  const given = asked && { asked, display: DISPLAY, theme: askedColours, night: layout?.theme?.nightMode, onClose: DISPLAY === 1 ? end : undefined };
  const home = layout && <LayoutEngine doc={layout} held={place?.kind === "saved" ? place.screen : undefined} onLeave={end} />;

  return (
    <div className="app">
      {home ? (
        place?.kind === "composed" && given && Asked ? (
          <PaneErrorBoundary key={given.asked.id} name="asked screen" instead={home}>
            <Suspense fallback={home}>
              <Asked {...given} />
            </Suspense>
          </PaneErrorBoundary>
        ) : (
          home
        )
      ) : (
        <div className="app-loading">
          <div className="app-loading-text">Loading dashboard…</div>
        </div>
      )}
      {offline && <div className="offline-banner">Reconnecting…</div>}
      {/* A key of its own: with the screen's, React would take the one for the other and begin the making again */}
      {given && makes && AskedMaker && (
        <PaneErrorBoundary key={`making ${given.asked.id}`} name="making of the asked screen" instead={<></>}>
          <Suspense fallback={null}>
            <AskedMaker {...given} />
          </Suspense>
        </PaneErrorBoundary>
      )}
      {here && (place?.kind === "working" || place?.kind === "failed") && <AskedNotice here={here} display={DISPLAY} look={messageLook} theme={messageColours} />}
      <ScreenMessage display={DISPLAY} look={messageLook} theme={messageColours} />
    </div>
  );
}
