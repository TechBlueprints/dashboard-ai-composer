# Cameras

Live pictures, packed against the arm and the top bar as large as they fit: the cameras where a person is
moving or was in the last five minutes, the newest first, and the usual ones while nobody is. Each has its
name over it, lit with `Now` while somebody is there. The bottom bar says why these are up.

Drawn by `../../LcarsCameraWall.tsx`; which cameras are up is worked out in `../../../lib/cameraWall.ts`.

Data: `camera-wall.schema.json`, which is empty. Who is moving comes from the detector by a connection of its
own and the pictures from the camera server, so there is no feed to name. The usual cameras are the
dashboard's `[camera-wall] default_cameras`.

## Does it need a model?

**Procedural.** The detector says where a person is; the rest is counting and packing.

## What it does with any data

| Data | What is drawn |
|---|---|
| A camera that sends nothing, or stopped | Its card says `Connecting`, then `No picture` after ten seconds. |
| The camera server does not answer | `Waiting for the cameras`, with a warning on the arm, and it is tried again every five seconds. |
| The detector does not answer | A warning on the arm, and the usual cameras stay up. |
| No usual camera is set and nobody is moving | An empty frame that says `Nobody moving`. |
| A long name | Drawn at down to half its size. With twelve cameras up, one of 46 letters needs 120 units. |

## Room

24 rows, which only divide the arm: the pictures take whatever height the frame has. 120 units beside the arm
hold twelve cameras and a name of 46 letters; 44 hold two cameras with short names.

Measured with `node scripts/lcars-home-room/measure.mjs` (`../room.json`), on drawn pictures and no camera.

## In a description

- Its frame says `"holds": true`. A video that leaves the page starts again from nothing, with a gap and a
  smeared picture, and a frame that holds is never taken away for another one.
- It may stand first with the screen's title, and have the clock.
