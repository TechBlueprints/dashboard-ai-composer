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
| `<name>.looks.tsx` | `export const looks: Record<string, Look> = { plain: { themes, Screen, MessageFrame } }` (`../looks/index.ts` says what each part is given) |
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

## Where a pane stands in the catalogue

A catalogue entry is added at the end. `"after": "<pane>"` puts it behind that pane instead. The
order matters only to layouts already made: they are keyed to the catalogue as it was.
