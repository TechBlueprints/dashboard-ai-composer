# Panes, pages and looks a deployment brings

This folder is empty in the composer. A deployment's own panes stand here when its page is built,
beside the composer's. Nothing in the composer has to be edited.

A deployment kept outside this tree has a `frontend/` folder of its own, shaped like this one
(`src/deployment/…`, and any other file its panes need, at the place it would have here).
`../../../stage-frontend.sh <its frontend folder> <a stage folder>` lays the two together in the
stage folder, and the page is built or served from there; `deploy.sh` does this by itself.

Two files for each set of panes, with any name before the first dot:

| File | What it holds |
|---|---|
| `<name>.panes.tsx` | `export const panes: Record<string, ComponentType> = { "pool-temperature": PoolPane }` |
| `<name>.catalog.json` | `{ "panes": [ ... ] }`: one entry per pane, in the shape of `../panes/catalog.json` |

The pane itself can be in the same file or anywhere under this folder.

A catalogue entry is refused, and the deploy stops, when

- its name is one the composer already has, or one an earlier file brought, or
- it does not say whether it needs a model: `"inference": {"level": ..., "why": ...}` with the level
  `procedural`, `recommended` or `required` and one sentence of why
  (`server/providers/inference.py`).

A pane whose name is taken is left out of the page too, with a line in the browser's console.

`python3 server/providers/layout/catalog.py` prints the merged catalogue, or says what it
refused. `deploy.sh` ships that as `/etc/dashboard/panes.json`. The page reads the same files when
it is built.

Feeds a deployment brings are on the server side: `[feeds] modules` in `dashboard.conf`
(`server/spool/feeds.py`, `_add_deployment_feeds`).

## Pages

`<name>.pages.tsx` adds whole pages, each drawn at `/?mock=<its name>` and loaded only when asked for:

```tsx
export const pages = {
  "pool-test": () => import("../pool/TestPage").then((m) => m.TestPage),
};
```

## Looks

A look is a whole-screen design that draws a layout state in place of its packed panes. LCARS is
the composer's own (`../lcars/look.tsx`). A deployment adds one with two files:

| File | What it holds |
|---|---|
| `<name>.looks.tsx` | `export const looks: Record<string, Look> = { plain: { themes, Screen, MessageFrame } }` (`../looks/index.ts` says what each part is given, and names two more for a screen asked for in a sentence) |
| `<name>.catalog.json` | `{ "looks": [ ... ] }`, beside or without `"panes"`: one entry per look |

A catalogue entry for a look:

```json
{
  "name": "plain",
  "title": "Plain",
  "description": "A clock and the place, on paper or in ink.",
  "themes": ["paper", "ink"],
  "settings": {"Size": ["roomy", "dense"]},
  "inference": {"level": "procedural", "why": "It draws the clock and the place it is given."}
}
```

- `name`: lower-case letters and digits. A layout asks for the look with `"screen": "plain"` in a
  state, and `/?mock=plain` draws it on any dashboard.
- `themes`: its colour themes, its own first. A layout picks one with `theme.plain`, and may give
  it a last day with `theme.plainUntil` (`YYYY-MM-DD`); `&theme=` on the address wins.
- `settings`: optional. `{"Size": [...]}` allows `theme.plainSize` with one of those values. The
  screen is handed the layout's whole `theme` block and reads its own keys.
- `inference`: as for a pane.

An entry is refused, and the deploy stops, when the name is taken or is not lower-case letters and
digits, when it lists no themes, or when it does not say whether it needs a model.

The server checks every layout against these entries, and the MCP server's colours tool offers
each look's themes (`plain`, `plain_until`). A state that names a look the page does not have
shows its packed panes.

`MessageFrame` is optional. A message over the whole display (`../ScreenMessage.tsx`) is framed by
the look the display's states are drawn by, or by the one the layout names in `theme.look`. A
look without a frame gets the page's plain one. A display of packed panes only gets the first
look that has a frame, which is LCARS unless a deployment says otherwise with `theme.look`.

A look file is loaded with the page, so keep it light: load the screen's own code and styles
when the screen is first shown, as `../lcars/look.tsx` does.

## An LCARS screen of its own

LCARS draws the Airstream's and the travel dashboard's screens itself. A deployment brings the
screen of another dashboard, in the same look, as `<name>.lcars.tsx`:

```tsx
import type { OwnScreenProps } from "../lcars/LcarsMock";
export const screens = { workshop: ({ theme, display }: OwnScreenProps) => <WorkshopScreen theme={theme} /> };
```

The key is the dashboard's name (`[dashboard] name` in `dashboard.conf`). A layout state of that
dashboard with `"screen": "lcars"` is then drawn by it, as is `/?mock=lcars`, and `&dash=workshop` draws it
anywhere. No catalogue entry is needed: the look, its themes, its settings and its message frame are
LCARS's. Build it from the kit's parts (`lcars-ai-composer`) in `LcarsScreen` of `../lcars/kit.tsx`.
It is loaded with the LCARS look, not with the page.

## A home screen as a description

A dashboard's LCARS home screen can be a file of data in place of code: which columns it has, what
stands in each, and which feed each thing is read from. The kit's composer draws it
(`../lcars/home/HomeScreen.tsx`), and no model has a part in it.

**No display is drawn from one by itself yet.** With `&home=described` on the address, a dashboard
that has a description for that display is drawn from it. Without that, or without a file, its
screen is the one written in code.

A deployment keeps one file for each display beside its layouts,
`layouts/home/<dashboard>.<display>.json` (`1` for the first display, `2` for a second), and
`stage-frontend.sh` lays them in `home/` in this folder when the page is built. Where a layout has
several states with an LCARS screen, a state may have a file of its own,
`<dashboard>.<display>.<state>.json`, and each of them one more for a display that stands upright,
`….portrait.json`. The plainer file stands in for one that is not there.

```json
{
  "ask": "What the screen is for, in a sentence.",
  "touch": true,
  "set": {
    "title": "{here.title}",
    "clock": "weather",
    "columns": [
      { "width": 3, "frames": [
        { "id": "photo", "title": "Places nearby", "about": "generate", "holds": true,
          "widgets": [{ "widget": "place-photo", "data": { "reads": "activities" } }] }
      ] },
      { "width": 2, "row": { "least": 3.8, "most": 6 }, "frames": [
        { "id": "weather", "title": "Atmospheric", "about": "link",
          "widgets": [{ "widget": "weather-days", "data": { "reads": "weather" } }] },
        { "id": "plan", "title": "Itinerary", "about": "mission",
          "widgets": [{ "widget": "day-plan", "data": { "reads": "itinerary" } }] }
      ] }
    ]
  }
}
```

- `set` is the kit's set screen; its README ("A screen you lay out yourself") and its
  `src/composer/spec.ts` say what a column and a frame may have. How many rows a frame gets
  follows what it holds now, unless the file says a number (`rows`).
- `touch`: the display is touched, so a frame can be given its whole column for a minute.
- `scale`: how large it is drawn. Left out, a second display takes the scale it has now. `"width"` is
  for a display that stands upright: as large as on one as high as this one is wide.
- A widget is one of the kit's, with its data as values or as pointers (`"{weather.current.uv}"`),
  or one of the dashboard's own whole frames, which names the feed it reads. Those have a page, a
  schema and a measured room in `../lcars/home/` (`widgets/`, `room.json`).
- Beside the feeds there is `here`: `{here.title}` is the place we are at and `{here.wider}` the
  wider one, as the screens written in code name them; `{here.stop}` is the place we stopped at, and
  `{here.name}` the dashboard's own name.

**Another widget of the dashboard's own.** Register it in `../lcars/home/widgets.tsx`
(`ownWidget`), give it a page and a schema in `../lcars/home/widgets/`, and measure its room:
`node scripts/lcars-home-room/measure.mjs --widgets=<its name>` draws it alone at many sizes with
made-up data (`scripts/lcars-home-room/bench.tsx`), and `--verify` then holds the numbers in
`room.json` to the drawing, in every theme.

**A display read from across a room.** `"far": true` draws a first display as large as a second one
is drawn, and with `"scale": "width"` by that and its shape.

**Widgets a deployment brings.** A frame that only this deployment has, such as one about its own
feeds, is registered in a file of the overlay, `src/deployment/<anything>.home.tsx`, which calls the
kit's `ownWidget` for each. Its page, schema and `room.json` stay in the overlay too. For the bench
the overlay has two files in `scripts/lcars-home-room/`: `<anything>.bench.tsx`, which exports a
`bench` with made-up feeds (`Brought` in `bench.tsx`), and `<anything>.widgets.json`:

```json
{ "room": "../../src/<folder>/room.json",
  "widgets": { "<name>": { "data": { "reads": "<feed>" }, "rows": [3, 5, 8] } } }
```

`measure.mjs` is then run in the staged folder, where both halves lie together.

**Live video in a frame** (`camera-wall`). Give the frame `"holds": true`: it is then never taken off
the page for another frame, which would stop the video and start it again from nothing.

**Before a description takes the place of a screen in code**, draw both on the same feeds at the
display's true size and compare the pictures dot by dot.

## What a saved screen is called

Where a screen can be [asked for in a sentence](../../../docs/DASHBOARD_MCP.md#a-screen-from-a-sentence), a
description may say beside its `ask` what people call the screen:

```json
{ "ask": "What the screen is for, in a sentence.", "called": ["the weather", "the pool"], "set": {} }
```

"Show me the weather" and "Can we see the pool, please?" then bring it at once, with no model asked. The whole
sentence has to be the name: "Show me the weather for tomorrow's match" goes to the model, which is told the names
too. So name only what the screen shows whole. A name that two screens have is no one's: the model chooses.
Without `called`, a screen is found by its state's name and its frames' titles.

## Where a pane stands in the catalogue

A catalogue entry is added at the end. `"after": "<pane>"` puts it behind that pane instead. The
order matters only to layouts already made: they are keyed to the catalogue as it was.
