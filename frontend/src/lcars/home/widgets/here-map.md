# Where we are

A map under its whole frame. Standing still it shows the area of the places nearby and stays put, with a mark
for where we are and one for the place in the picture (`place-photo`), with its number, its name and how far
it is. Under way it follows us.

Drawn by `../../LcarsHereMapPane.tsx`.

Data: `here-map.schema.json`.

## Does it need a model?

**Procedural.** The area is the one that holds nearly all of the places; the names are placed by the page.

## What it does with any data

| Data | What is drawn |
|---|---|
| No position | The map is centred on the places. |
| No position and no places | The frame is empty. |
| A place far from all others | The map does not grow for it until it is the one in the picture. |

## Room

37 units high at least, and 76 units beside the arm: a long name of an area with the clock beside it needs
that. A usual name fits in 55, and `Map`, which it says under way, as well.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- Give it the same `places` as the `place-photo` on its screen: both follow one list and one clock.
- The map's credit stands in its bottom bar, and has to stay readable.
