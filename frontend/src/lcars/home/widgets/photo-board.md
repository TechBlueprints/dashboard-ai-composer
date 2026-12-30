# Photo board

A wall of cards of several sizes beside one that is featured: the household's own photos of the area, with
a place nearby after every five. One card changes at a time, by the clock. Each has its name over its
picture, and a number that is also its mark's on the map.

Drawn by `../../LcarsBoardPane.tsx`; which cards are up is `useBoardState` there.

Data: `photo-board.schema.json`.

## Does it need a model?

**Procedural.** The cards are dealt from two lists by the clock, each to the card its shape fits best.

## What it does with any data

| Data | What is drawn |
|---|---|
| No photos of the household's own | Places alone, after a wait of four seconds. |
| A clip or a live photo | A still. |
| A display 1080 px high | Seven cards in place of thirteen. |
| A long name | Drawn smaller, then on two lines. Never cut. |

## Room

150 units beside the arm and 60 high: thirteen cards with long names hold there. It has no rows of its own
and takes all it is given.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`).

## In a description

- One on a screen. The screen's map marks the cards that are up, so the two are given the same ones
  (`SharedBoard` in `../widgets.tsx`).
- Give it `holds`, and a column of its own.
