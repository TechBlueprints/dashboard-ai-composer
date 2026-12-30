# Where the power goes

A row for each: the bank, the shore line and the charger in words; the flows of power as bars, each against
what it can carry; the temperatures on one scale, with a mark at freezing. The arm names the rows.

Drawn by `../../LcarsPowerFrames.tsx` (`LcarsDistributionPane`).

Data: `power-distribution.schema.json`.

## Does it need a model?

**Procedural.** Figures, and levels by the table that comes with the feed (`docs/FEED_CARDS.md`).

## What it does with any data

| Data | What is drawn |
|---|---|
| A flow that is at zero | Its name alone, dark. |
| No sensor for a temperature | Its row is left out. |
| The readings are old | Drawn dark after a day. The `power-stores` on the screen says since when. |
| No readings yet | `Awaiting power data`. |

## Room

16 rows, with every reading there, and 38 units beside the arm.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- Say `rows` of 16: it draws the rows it has, whatever its frame was given.
