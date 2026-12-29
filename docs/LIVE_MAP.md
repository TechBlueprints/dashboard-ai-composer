# The LCARS screens' live map: whose it is, and how to change it

Two maps are built in. Every screen draws Esri's until the setting below says otherwise.

| | Esri | OpenFreeMap |
|---|---|---|
| What comes | Pictures in one set of greys, recoloured here | Shapes, drawn here in the theme's colours |
| Key, account | None | None |
| Terms | Not confirmed for use without a key (`frontend/src/lib/mapTiles.ts`) | Any use; it promises nothing and may end without notice |
| Its future | No longer updated; retires in December 2029 | Runs on donations; can be run on a server of one's own |
| Needs | Nothing more | WebGL 2, and a library of 420 KB compressed from the dashboard itself |
| On a television | Drawn at twice its size, so soft | Sharp, in the screen's own typeface, with more towns and roads named |

This is about the LCARS screens only: the photo board's map, and the map
under a widget. The three panes outside them (`MapPane`, `MapExplorerPane`,
`ActivitiesGridPane`) and the satellite pictures are Esri's as before.

## Turning it on and off

**On one screen, for a look.** Add `map=openfreemap` to the address. On a
dashboard whose second display has the photo board:

    http://<dashboard>/?display=2&map=openfreemap

On any other: `/?mock=lcars&display=2&map=openfreemap`. Without the word, or
with `map=esri`, the screen is as it was. The address wins over the setting,
and nothing is stored.

**On a dashboard, to stay.** In its layout, in `theme`:

    "theme": {"nightMode": "auto", "lcarsMap": "openfreemap"}

and deploy. To turn it off again, take `"lcarsMap"` out, or make it `"esri"`,
and deploy.

## When it cannot be had

Esri's map stands in, by itself, and the credit changes with it. Tried
2026-12-25 on the built page with the service cut off in the browser
(`node frontend/scripts/lcars-map-check.mjs`, sixteen cases):

| What goes wrong | What the screen does |
|---|---|
| No WebGL 2 | Esri's at once; the library is not even loaded |
| The library or its worker does not load | Esri's in about half a second |
| The service refuses, has a fault, or another page answers for it (a hotel's sign-in) | Esri's in about half a second |
| The service is silent | The bare land for 20 seconds, then Esri's |
| **The service is lost while the map is up** | Nothing: the map asks for nothing more, so it stays whole, through night, an alert and a change of theme |
| ...and then the area changes | Esri's comes, at the new place |
| All networks are lost, and the area changes | The old map stays, with holes where it is new. When the network is back it heals by itself, in half an hour at most |
| The graphics process ends | OpenFreeMap's draws itself again. If the graphics never come back: Esri's after 20 seconds |

- The map that is up stays until the other is all there, so there is no gap
  between them.
- After a failure the page leaves OpenFreeMap alone for half an hour, then
  tries again under Esri's map, which is taken away only when the other is
  whole.
- In no case did the page go down or the places' marks go missing.

## How it is built

- `frontend/src/lcars/LiveMap.tsx`: every live map of these screens. Reads the
  setting, draws one map or the other, changes over, shows the credit or
  hands it to a frame (`onCredit`, `MapCreditLine`). The marks and the
  fitting are Leaflet's on both.
- `LiveMap.css`: how a live map lies under its frame, and the credit in a
  frame's bottom bar. The board's map (`LcarsBoardMapPane.tsx`) and a map
  widget's (`widgets/LiveGround.tsx`) both use it.
- `ThemedTiles.tsx`: Esri's tiles, recoloured. `OpenTiles.tsx`: OpenFreeMap's
  map, laid under Leaflet's marks and following where it looks.
- `openMap.ts`: how each shape is drawn, and all that knows of MapLibre GL.
  Loaded only when this map is drawn. The ordinary bundle is 145 KB
  compressed with and without it; an LCARS screen loads 1.4 KB more.
- The two lie on each other to the pixel, from a town to a continent, at
  1080 lines and on a 4K set (compared by where land meets water).
- **The build is for ES2021, not ES2020.** For the older one the build tool
  (esbuild 0.25) breaks the map library, in the built page only: it rewrites
  `let t = a; return t ||= b` into code that names a variable it has dropped.
  So try a change to this map on a built page too (`npx vite preview`).
- What it costs: `frontend/scripts/lcars-map-trial/README.md`.
- Whose work it is built with: `frontend/public/third-party-licences.txt`,
  written by `frontend/scripts/third-party-licences.mjs`. MapLibre GL is under
  BSD-3-Clause; the 23 packages it brings are under MIT, ISC, BSD or a choice
  of MIT and Apache 2.0.
