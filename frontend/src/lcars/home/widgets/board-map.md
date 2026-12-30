# Board map

A map that fills its frame, with a numbered mark for each card on the photo board and its place's name where
there is room. The featured card's mark stands in front. The map shows the whole area and stays put; only
the marks move. The bottom bar credits the map's makers and counts the places.

Drawn by `../../LcarsBoardMapPane.tsx`; the ground under the marks is in `docs/LIVE_MAP.md`.

Data: `board-map.schema.json`.

## Does it need a model?

**Procedural.** Marks at the positions the feeds give, on a map fitted round all of them.

## What it does with any data

| Data | What is drawn |
|---|---|
| Cards at one spot | One ring, with a line out to each number. |
| A card with no position | It has no mark. |
| No position of our own | The map is fitted round the pictures and places alone. |
| No places yet | The bar says `Awaiting places`. |
| No photo board on the screen | Nothing is drawn. |

## Room

54 units beside the arm, or the line that credits the map's makers is cut. It holds from 12 units high; it
asks for 20, under which hardly a name has room.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- It needs `photo-board` on the same screen.
- Give it a height of its own (`high`): it has no rows to share with the frame over it.
