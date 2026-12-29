/**
 * OpenFreeMap's map in a MapContainer, under all that Leaflet draws: the
 * marks, the lines and the fitting stay Leaflet's, and this follows where it
 * looks. The library behind it is loaded by this piece, when it is drawn
 * (openMap.ts).
 *
 * It says when the map is all there and when it is not to be had. What is
 * shown then is not its business (LiveMap.tsx).
 */

import { useEffect, useRef } from "react";
import { useMap } from "react-leaflet";
import type { OpenMapHandle, View } from "./openMap";
import { MapColours, read, type Colour } from "./ThemedTiles";
import { useRepaint } from "./repaint";

/** How long the map may take, from its first request to its last shape. On a
 *  slow machine it took 1.4 s (scripts/lcars-map-trial/README.md); a hotel's
 *  network is slower than the machine. */
const ANSWER_MS = 20_000;

/** The greys of Esri's tiles, for a theme that leaves a map uncoloured. */
const PLAIN: Colour[] = [[36, 36, 36], [72, 72, 72], [200, 200, 200]];

/** Whether this browser can draw it at all, asked without the library. */
function able(): boolean {
  const gl = document.createElement("canvas").getContext("webgl2");
  gl?.getExtension("WEBGL_lose_context")?.loseContext();
  return gl !== null;
}

export function OpenTiles({ names, onDrawn, onLost }: { names: boolean; onDrawn: () => void; onLost: (why: string) => void }) {
  const leaflet = useMap();
  const box = useRef<HTMLDivElement>(null);
  const probes = useRef<HTMLSpanElement>(null);
  const colours = useRef(PLAIN);
  const map = useRef<OpenMapHandle | null>(null);
  const tell = useRef({ onDrawn, onLost });
  tell.current = { onDrawn, onLost };

  // The colours, looked at after every redraw, and before the map is made
  useRepaint(probes, "i");
  useEffect(() => {
    const now = [...(probes.current?.children ?? [])].map(read);
    const next = PLAIN.map((plain, i) => (now.includes(null) ? plain : now[i]!));
    if (String(next) === String(colours.current)) return;
    colours.current = next;
    map.current?.wear();
  });

  useEffect(() => {
    let over = false;
    let timer = 0;
    const lost = (why: string) => {
      if (over) return;
      over = true;
      window.clearTimeout(timer);
      tell.current.onLost(why);
    };
    // Nothing is drawn while the page is not seen, so that time is not counted
    const late = () => {
      timer = document.hidden ? window.setTimeout(late, ANSWER_MS) : 0;
      if (!timer) lost(`not all there after ${ANSWER_MS / 1000} seconds`);
    };
    const asked = () => {
      if (!over) timer ||= window.setTimeout(late, ANSWER_MS);
    };
    const drawn = () => {
      window.clearTimeout(timer);
      timer = 0;
      if (over) return;
      // For a check, or whoever measures, to see
      box.current!.dataset.drawn = "";
      tell.current.onDrawn();
    };

    const view = (): View => ({ ...leaflet.getCenter(), zoom: leaflet.getZoom() });
    let seen = "";
    const follow = () => {
      const now = view();
      if (JSON.stringify(now) === seen) return;
      seen = JSON.stringify(now);
      map.current?.look(now);
    };
    const resize = () => map.current?.resize();

    let gone = false;
    asked();
    if (!able()) lost("this browser has no WebGL 2");
    else
      import("./openMap")
        .then(({ openMap }) => {
          if (gone || over) return null;
          return openMap(box.current!, { view, colours: () => colours.current, names, onAsked: asked, onDrawn: drawn, onFault: lost });
        })
        .then((made) => {
          if (gone) return made?.remove();
          map.current = made;
          // It may have been turned or resized meanwhile
          resize();
          follow();
        })
        .catch((e) => lost(String(e?.message ?? e)));
    leaflet.on("moveend", follow);
    leaflet.on("resize", resize);

    return () => {
      gone = over = true;
      window.clearTimeout(timer);
      leaflet.off("moveend", follow);
      leaflet.off("resize", resize);
      map.current?.remove();
      map.current = null;
    };
  }, [leaflet, names]);

  return (
    <>
      <div ref={box} style={{ position: "absolute", inset: 0 }} />
      <MapColours of={probes} />
    </>
  );
}
