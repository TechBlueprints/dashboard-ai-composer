# Under way

The speed as one large figure, and under it two lines: how far the last stop is behind, with its name, and
the position. The bottom bar says what the position is from.

Drawn by `../../LcarsMotionPane.tsx`.

Data: `motion-speed.schema.json`.

## Does it need a model?

**Procedural.** A speed, a distance as the crow flies and two angles.

## What it does with any data

| Data | What is drawn |
|---|---|
| The position is old | The speed and the position are drawn dark at once, not after a day, and the bottom bar says since when. |
| No speed | The figure is `--`. |
| No last stop, or no position | The line says `Not known`. |
| A long name | Drawn smaller. |

## Room

4 rows at least, 6 as a rule, 9 at most: the last two are the lines, the others the speed's. 50 units beside
the arm with the clock in its bar; with the screen's title in it as well, 68.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- It says what the position is from only for the sources it knows.
