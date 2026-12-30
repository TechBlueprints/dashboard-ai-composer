# The pair: its stores

The first half of one instrument in two frames, back to back. The stores are gauges in two bands, the
batteries over the propane and the water. Its arm, on the right, names the rows of the second half
(`power-pair-readings`), which stands to the right of it.

Drawn by `../../LcarsPowerPane.tsx` (`LcarsPairStores`).

Data: `power-pair-stores.schema.json`.

## Does it need a model?

**Procedural.** Levels by the table that comes with the feed (`docs/FEED_CARDS.md`).

## What it does with any data

| Data | What is drawn |
|---|---|
| The readings are old | The bottom bar says since when, and after a day both halves are drawn dark. |
| No readings yet | `Bank` alone on the arm. |

## Room

67 units high at least, 97 as a rule, and 44 units beside the arm.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- Never without `power-pair-readings` in the next column, as tall as it and with the same `reads`.
- Its arm is on the right wherever it stands, and its rows are its own, whatever `rows` say.
- `key` puts a key for another of the layout's states in the bottom bar.
