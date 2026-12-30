# The stores

The batteries, the propane and the water. `upright` they are gauges side by side, in three groups. Without it
they lie down, a store a row, under a row for the bank with its charge and what it is doing.

Drawn by `../../LcarsPowerFrames.tsx` (`LcarsStoresPane`).

Data: `power-stores.schema.json`.

## Does it need a model?

**Procedural.** Levels by the table that comes with the feed (`docs/FEED_CARDS.md`); a waste tank is in trouble when full, the others when empty.

## What it does with any data

| Data | What is drawn |
|---|---|
| A sensor that says nothing | `--`, dark. It is not at zero. |
| The readings are old | The bottom bar says since when, and after a day they are drawn dark, with nothing lit. |
| No readings yet | `Awaiting power data`. |

## Room

Upright 6 rows at least, 8 as a rule and 12 at most. Lying down 7 rows, for a bank and six stores. 77 units
beside the arm, measured upright with ten gauges, the title and the clock.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- `key` puts a key for another of the layout's states in the bottom bar.
- Lying down it has two breaks between its rows: say `"breaks": 2`, and its edges meet those of a frame with
  as many rows beside it.
