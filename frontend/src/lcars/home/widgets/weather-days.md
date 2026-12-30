# Weather and the days ahead

The weather now with its figure, the sky and the wind in words, and beside it the days ahead: a column for
each, a row for each reading. With more rows it says more: the high and low, the chance of rain, the UV,
then the temperature at times of the day, and the sun's hours last.

Drawn by `../../LcarsEnvironmentPane.tsx`.

Data: `weather-days.schema.json`.

## Does it need a model?

**Procedural.** Figures, words for a weather code and a colour over a line, by the table that comes with the feed (`docs/FEED_CARDS.md`).

## What it does with any data

| Data | What is drawn |
|---|---|
| The readings are old | The bottom bar says since when, no day is called today, and after a day it is drawn dark. |
| A reading no day has | Its row is left out. |
| No readings yet | The sky's line says `Awaiting sensor data`. |

## Room

5 rows at least, 9 at most, and 58 units beside the arm.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- `rows` is the most rows it draws. In a frame with one more they are higher, for its large lines.
- `place` is the place the readings are for, in the bottom bar.
