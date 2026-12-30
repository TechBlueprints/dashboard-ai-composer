# Spool + Layout Architecture

*The 2026-07 refactor: providers spool to disk, the UI serves the spool, and
a layout provider (LLM-driven with static fallback) decides what the UI shows.*

## Overview

```
providers ──(triggers: motion / intervals)──> SpoolScheduler ──> SpoolStore
                                                                    │
   /var/cache/dashboard/spool/<feed>.json  <────────────────────────┘
                                                                    │
frontend (React SPA) <── /api/manifest + /api/feed/<name> <── HTTP layer
```

- **Providers never run in the HTTP request path.** The `SpoolScheduler`
  (server/spool/scheduler.py) refreshes each feed per its `RefreshPolicy`
  and on motion triggers; results are written atomically to the spool.
- **The UI never triggers work.** It polls `/api/manifest` (ETag/304, ~3s)
  and refetches only feeds whose content-hash version changed. Changed feeds
  re-render only the subscribed panes — the page never reloads for data.
  A full reload happens only when `deploy_version` changes. Once a minute it
  asks for the manifest whole, for the times of the feeds that did not change.

## Feeds

A feed is one JSON envelope: `{feed, version, updated, source, card, data}`. `card` has the units of the
readings, the lines they change level at and how old they may be ([FEED_CARDS.md](FEED_CARDS.md)); a feed with
nothing to say there has none. What is no JSON (a date, a
set, not-a-number) is refused: the feed stays as it was, and the log says why.
`version` is a hash of `data` and `card` — identical refetches don't bump it. Feed
registration (server/spool/feeds.py `build_feeds`) is gated on the
dashboard's config: no `[education]` section → no canvas feeds; no
`[location]` → no gps/motion/weather/activities feeds and no MotionManager.

| Feed | Refresh | Notes |
|---|---|---|
| gps, motion | 5s, volatile (memory-only) | payload excludes per-poll timestamps so version is stable while parked |
| peplink | 15s, volatile | reads the provider's own 30s poll state; no feed until the router has answered once |
| victron | 5m | a stand-in from the configuration never takes the place of a reading, however old |
| weather | 10m or moved 5mi | |
| activities | 1h / moved 1mi / new day, stopped only, network-gated | progressive writes as categories complete; photo enrichment re-writes |
| photos | 30m / moved 1mi / new day, stopped only | |
| nearby-place | 12h / moved 0.25mi, stopped only, network-gated | lodging + neighbourhood lookup |
| airstream-photos | 24h | |
| itinerary | 1m, only with `[itinerary] file` | today's plan from a local file ([format](ITINERARY.md)), with the minutes until each thing |
| canvas / school-calendar | 15m / 6h | only with `[education] provider` |
| layout.\<formfactor\> | on catalog/config change; hourly LLM retry while on static fallback | |
| config | startup | dashboard identity |
| scheduler | 60s heartbeat | liveness visible in the manifest |

Policies are config-overridable: `[spool] activities = time=2h, distance=5mi`.
Trigger semantics: motion-stopped → plain trigger (policies still rate-limit);
significant move and `/api/refresh` → forced (regenerate now). Failures keep
the last-good envelope (stale-on-error) with a 60s/300s backoff. A search that
found nothing is repeated after 15 minutes (places) or 5 (pictures); at a new
stop the places of the last one leave the screen meanwhile.

### Old data

A source that stops answering leaves its last readings on the screen, so the
screen has to say when they are from. `updated` is when a feed was last
fetched. A feed that hands on readings from another time says so in its source
(gps, motion, peplink, victron and canvas do):

- `source.read`: when the readings are from. Victron's service answers with the
  last it was sent, even when the system itself has been off for months. A part
  of canvas that got no answer stays as it was last read, and the feed is then
  as old as that part. `source.parts` has the time of each such part, and the
  school's alerts go by their own part's.
- `source.stand_in`: true for a fixed copy from the configuration
  (`static(...)` in `victron_sources`), shown because nothing was ever read. It
  raises no alert.

In a pane, `useOldData("victron")` (frontend/src/lib/useFeed.ts) is null while
the data may be shown as now, and else says when it is from, or that it is a
stand-in. How old each feed may get is on its card ([FEED_CARDS.md](FEED_CARDS.md));
the words for a moment are in frontend/src/lib/feedAge.ts. The LCARS frames say it in their bottom bars.

## HTTP surface

- `GET /api/manifest` — `{deploy_version, server_start, feeds: {name: {version, updated}}}`, ETag over versions only.
  A feed's entry also has `read` and `stand_in` where its source has them.
- `GET /api/feed/<name>` — envelope verbatim, `ETag: <version>`, 404 unknown / 503 not-yet-spooled.
- `POST /api/refresh[?feed=<name>]` — force a feed (or the location sweep), with the
  header `X-Dashboard-Action`.
- `POST /api/tv-input?to=dashboard|previous` — switch the TV's HDMI input, only where
  `[tv-input]` is enabled and only with the header `X-Dashboard-Action: tv-input`.
- `POST /api/tv-cast?tv=<id>|all&on=0|1` — start or stop the mirror of the second display on
  a Cast TV (`all` only stops), only where `[tv-cast]` is enabled and only with the header
  `X-Dashboard-Action: tv-cast`. 404 for a TV not in the feed `tv-cast`, 409 for a fifth TV.
- The older addresses (`/api/weather`, `/api/activities`, ...) give one feed's data without the
  envelope. All of them: [API_REFERENCE.md](API_REFERENCE.md).

## Layout provider

A new provider type (server/providers/layout/), config-driven like every
other chain:

```ini
[layout]
provider = layout-chain
sources = llm, static        ; "static" alone = LLM kill-switch
form_factors = landscape, portrait
llms = openwebui(model: my-model)
```

**Division of labor (layout/v2):** the LLM makes *editorial* choices only —
which panes appear per state, their `weight` (importance), what `group`s
together as a composed unit, and what `rotation`s take turns in one slot
(rotation members can be groups: rotating grouping sets). All geometry is
computed client-side by a deterministic packer, so gaps and overlaps are
impossible by construction.

- **Pane catalog** (frontend/src/panes/catalog.json, deployed to
  /etc/dashboard/panes.json) carries the facts: `topic`, `description`,
  `size {min, max}` (screen-fraction budget costs), `aspect`
  (strict / preferred / `any` — any-aspect panes reflow themselves with CSS
  container queries), `preference: "always"`, `conflictsWith` (panes whose
  content this one already includes — never visible simultaneously, sharing
  a rotation is fine), `alertHint`, and `inference` (whether the pane needs
  a model: docs/REGISTRY_AND_EXTENSIONS.md). The deployed file is this one
  with the panes a deployment brings (frontend/src/deployment/) added;
  `python3 server/providers/layout/catalog.py` prints it.
- **Looks** are in the same file, under `"looks"`. A look is a whole-screen
  design that draws a state in place of its packed panes: a state asks for
  one with `"screen": "<name>"`. Each entry lists the look's colour themes
  and its own settings, and the layout check (schema.py) reads them from
  there: for a look named `lcars`, `theme.lcars` is one of its themes,
  `theme.lcarsUntil` the last day they are drawn, and `theme.lcarsMap` one
  of the values of its `Map` setting. `theme.look` names the look that
  frames a message where no state names one. Any other key in `theme`,
  apart from `nightMode`, is refused. LCARS is this tree's only
  look; a deployment brings others (frontend/src/deployment/README.md).
  The page's side is frontend/src/looks/index.ts. A look's screen is told
  the name of the state that shows, so it can draw a different one for each,
  and which states take turns with it, so it can have a key for another.
- **Budget rule:** per state, chosen slots' minimum costs must sum to ≤ 1.0
  (pane = size.min; group = Σ member mins; rotation = max member cost).
  Validated server-side; the LLM repair round fixes violations.
- **Alerts** (server/spool/alerts.py → the volatile `alerts` feed) are
  descriptive text + severity per pane ("Toilet tank 88% — needs dumping",
  warning|critical). The LLM prompt includes them and must keep critically
  alerting panes directly visible; layouts regenerate when the alert set
  changes (10-min cooldown). Where a reading becomes one is the table of
  lines the screens draw by ([FEED_CARDS.md](FEED_CARDS.md#the-table-of-lines)).
- **Schema** `layout/v2` (schema.py, stdlib-only): `states` (first matching
  `when` wins; when-less states form the dwell ring) → `slots`
  `[{pane|group|rotation, weight}]`. No grid, no areas.
- **Static** layouts (the deployment's `layouts/`) are the offline fallback and
  the LLM's few-shot example; `?layout=static` on the app URL (or
  `/api/refresh?feed=layout&source=static`) pins them. One whose file was
  written again, as by a deploy, is on the screen within seconds.
- **Packer** (frontend/src/layout/packer.ts): recursive binary space
  partition over the viewport honoring min/max/aspect/weight; groups pack
  recursively inside their slot (GroupBox).
- Layouts spool as `layout.landscape` / `layout.portrait` — the UI treats
  them like data feeds, so a regenerated layout hot-swaps in place.

## Frontend

`frontend/` (Vite + React + TS, builds to static files served by nginx from
/var/www/dashboards/app):

- `lib/manifest.ts` — the manifest poller described above.
- `lib/feedStore.ts` + `lib/useFeed.ts` — per-feed subscriptions
  (`useSyncExternalStore`); localStorage last-known-data for instant boot.
- `layout/LayoutEngine.tsx` — renders the layout document, matches `when`
  states, cycles the state ring; `layout/RotationSlot.tsx` cycles panes in a
  slot with swipe-to-advance.
- `panes/` — one component per catalog entry; `registry.tsx` maps names to
  components (a pytest cross-checks catalog ↔ registry ↔ shipped layouts).
- `lcars/home/` — draws an LCARS home screen from a saved description, on
  `&home=described` only (`src/deployment/README.md`, "A home screen as a
  description").
- One build serves every dashboard of a deployment: identity comes from the `config`
  feed at runtime, pane availability from the manifest, arrangement from the
  layout feed.

## Deploy / rollback

`./deploy.sh <host>` builds the frontend, ships everything (single SSH
session, tarball embedded base64), updates nginx, restarts the service.
To go back, deploy the version before.

A deployment is a folder of its own, named in `DASHBOARD_DEPLOYMENT` (the top
of `deploy.sh` lists what it may hold). Which config a host takes is listed in
its `deploy-hosts` (host-name
pattern, config, and whether the host's nginx and sshd are set up by
something else); `./deploy.sh <host> <dashboard.conf>` names one by hand.
Every layout in its `layouts/` is shipped, its `server/` packages go beside
`providers/`, and its `frontend/` is laid over this one when the page is
built (`stage-frontend.sh`), with the home screens in `layouts/home/`. The deploy stops before
it connects when a deployment's pane is refused by the catalogue.
`DEPLOY_DRY_RUN=1 ./deploy.sh <host>` prints what would run on the host and
sends nothing.
