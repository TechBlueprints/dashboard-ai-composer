# What each live map costs

The LCARS screens can draw Esri's live map or OpenFreeMap's
(`docs/LIVE_MAP.md`: which is drawn, how to change it, what happens when
one cannot be had). This folder puts either in the same frame, at the same
place, and measures it. It began as the trial of OpenFreeMap, 2026-12-25,
before that map was built in.

    cd frontend
    node node_modules/.bin/vite --config scripts/lcars-map-trial/vite.config.ts

Then <http://localhost:5185/?map=openfreemap&theme=picard&at=37.8,-122.35&zoom=10&scale=1>.
The words the address takes are at the top of `trial.tsx`; how to measure, at
the top of `measure.mjs`.

## The figures

A Mac laptop, the built page, the middle of three runs, each with an empty
cache. "Slow" is with no graphics card and the page's main thread held to a
quarter: a guess at a small kiosk, not a kiosk. "Work" is the processor time of
all the browser's processes over the first 8 seconds, less that of the same
frame with no map.

| | Map | From the map's server | All there after | Longest stop | Work |
|---|---|---|---|---|---|
| Wide, 1080 lines | Esri | 181 KB, 48 files | 0.5 s | under 0.05 s | 0.2 s |
| | OpenFreeMap | 730 KB, 9 files | 0.8 s | under 0.05 s | 0.5 s |
| Wide, slow | Esri | the same | 0.5 s | 0.07 s | 0.2 s |
| | OpenFreeMap | the same | 1.3 s | 0.47 s | 1.9 s |
| Near, slow | Esri | 231 KB, 56 files | 0.6 s | 0.07 s | 0.4 s |
| | OpenFreeMap | 329 KB, 9 files | 1.3 s | 0.33 s | 1.5 s |
| Wide, 4K at half size, slow | Esri | 77 KB, 16 files | 0.4 s | 0.07 s | 0.2 s |
| | OpenFreeMap | 1,197 KB, 25 files | 1.4 s | 0.47 s | 2.2 s |

- They were taken in a frame of 150 by 86 units. Since 2026-12-28 the page
  draws its frame with the kit's parts and the frame is the whole screen, so
  a new run has a larger map and its bytes are not these.
- They were taken with the trial's own drawing of the map. The one built in
  since gives the same within a run's own spread (one run each, wide and wide
  slow: 0.5 s and 1.3 s, the same bytes).
- That is once, when the map comes up. Standing still, neither adds anything
  that could be measured.
- **Not timed on a kiosk.**

## What was seen in the trial

- Wide, OpenFreeMap names over three times as many towns and shows the roads
  better. Near, the two show much the same; Esri's sets built-up ground and
  parks a shade apart, and ours does not, though the shapes for it are sent.
- It asks for a credit: "OpenFreeMap © OpenMapTiles Data from OpenStreetMap".
- The browser keeps the shapes for years, but the list that says where they
  are for only an hour. An address of an older list still answers (tried with
  one dated January 2025), so a page that has been up for long can move on.
