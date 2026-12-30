# Day's plan

The park with its hours, or the day's name, over today's bookings: a row for each with its time in the arm.
The next one is lit, twice as high, and says how long until it. A booking that needs something says what.

Drawn by `../../LcarsPlanPane.tsx`; how many rows it wants is `planDemand` there.

Data: `day-plan.schema.json`.

## Does it need a model?

**Procedural.** The rows, what is folded and what comes next are worked out from the bookings and the clock.

## What it does with any data

| Data | What is drawn |
|---|---|
| More bookings than rows | What is over goes first, then each takes one row, then the notes go, and only then is the end of the day left out and counted in the bottom bar. |
| A booking that is near, or needs something | The frame asks for its rows before the others in its column (`urgent`). |
| Nothing planned, no plans yet, or plans that cannot be read | One row says which. |
| Old plans | They say when they were read, and leave out the ride times, which change most. |
| A long name | Drawn smaller, then on two lines. Never cut. |

## Room

48 units beside the arm. Its rows are worked out from the day as it is now (`rows` in `../widgets.tsx`):
the numbers in `room.json` are only for a program that cannot ask.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- `roomy` is for a display across a room: every booking not yet over has two rows, while they fit.
- Where the display is touched, a key gives it the whole column for a minute (`View`), and `Close` gives it
  back.
