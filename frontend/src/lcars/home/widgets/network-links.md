# The ways out

The way home first, then the links to the internet: those in use, those held ready, those not up. A link's
lamp is filled while it is in use, and its line is what the router says of it, with its signal in fifths.

Drawn by `../../LcarsNetworkPane.tsx`, with the kit's watch list.

Data: `network-links.schema.json`.

## Does it need a model?

**Procedural.** Which link is in use is the router's word (`../../../panes/NetworkStatusPane.tsx`).

## What it does with any data

| Data | What is drawn |
|---|---|
| A link that is not up | Dark, and no warning: at many places some links have no cable or no signal. |
| The way home is not joined | It warns. |
| The model does not answer | A line `AI` says so; otherwise there is none. |
| More links than rows | The last row counts the ones left out. |
| The readings are old | The bottom bar says since when, and after a day they are drawn dark. |
| No readings yet | `Awaiting router`. |

## Room

3 rows at least, 7 as a rule, 12 at most, and 26 units beside the arm.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- `columns` of 2 suits a frame that is wide and low.
