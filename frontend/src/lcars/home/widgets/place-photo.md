# Place photo

One place nearby at a time, as large as its frame allows: a strip with its name, its kind and the drive to
it, over its picture. One of the household's own photos comes up among them the same way, and the bottom
bar says who took it. Two keys in the arm, and a swipe, go back and on.

Drawn by `../../LcarsPhotoPane.tsx`; the list and its clock are `../../../lib/useSpotlight.ts`.

Data: `place-photo.schema.json`.

## Does it need a model?

**Procedural.** The picture, the name and the order come from the feed and the clock. What is in the feed has a label of
its own (`docs/inference.json`).

## What it does with any data

| Data | What is drawn |
|---|---|
| No places yet | The strip says `Awaiting places`. |
| Several names joined by ";" | The first one. |
| No drive time | It is left out. |
| A clip or a live photo | A still. |
| A long name | Drawn smaller, then on two lines. Never cut. |

## Room

At least 6 rows and 76 units beside the arm: a long name with the second display's keys under the picture
needs that. Without the keys a usual name fits in 44. 15 rows is the arm's rhythm: the picture takes any
height.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- Give it `holds`: it is what a person may have a hand on.
- `tv` puts the keys of the second display in its bottom bar, and the list of screens that can be sent to
  over the picture's foot while it is open.
- `key` puts a key for another of the layout's states there instead.
