# The weather, a row a reading

The weather in a frame as tall as the screen. Above, the figure and five rows, each named on the arm: the
sky, the wind, the humidity, the pressure and the UV. Under them the days ahead, a column for each and a
row for each reading.

Drawn by `../../LcarsEnvironmentPane.tsx`, in its tall layout.

Data: `weather-now.schema.json`.

## Does it need a model?

**Procedural.** Figures, words for a weather code and a colour over a line, by the table that comes with the feed (`docs/FEED_CARDS.md`).

## What it does with any data

| Data | What is drawn |
|---|---|
| The readings are old | The bottom bar says since when, no day is called today, and after a day it is drawn dark. |
| A reading no day has | Its row is left out. |
| No readings yet | The sky's line says `Awaiting sensor data`. |

## Room

67 units high at least, 97 as a rule, and 48 units beside the arm.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- Its rows are its own: its frame has the height of its column, whatever `rows` say.
- With the clock its bar ends in the clock, with no block after it: the bar is short.
- `weather-days` is the same weather in a wide, low frame.
