# The pair: its readings

The second half of one instrument in two frames. Its arm, on the left, holds the figure of each row, and
beside it stand the row's words or bar. The names of the rows are on the arm of the first half
(`power-pair-stores`), to the left of it.

Drawn by `../../LcarsPowerPane.tsx` (`LcarsPairReadings`).

Data: `power-pair-readings.schema.json`.

## Does it need a model?

**Procedural.** Figures, and levels by the table that comes with the feed (`docs/FEED_CARDS.md`).

## What it does with any data

| Data | What is drawn |
|---|---|
| A flow that is at zero | No figure, and an empty bar. |
| The readings are old | Drawn dark after a day. The first half says since when. |
| No readings yet | `Awaiting power data`. |

## Room

67 units high at least, 97 as a rule, and 39 units beside an arm as wide as the others. Its own arm is wider,
for the figures: 16 units.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- Never without `power-pair-stores` in the column before it, as tall as it and with the same `reads`.
- Its arm is on the left wherever it stands, and its rows are its own, whatever `rows` say.
