# API reference

The server answers on port 5000 (`[server] port`). On a box nginx passes `/api/` on to it, so the page and
its data come from one address. Answers are JSON unless it says otherwise. The code is
`server/dashboard_server.py`.

**Nobody is asked who they are.** The server answers on its own box (`[server] bind`, `127.0.0.1`), and
nginx passes the network's requests on, so whoever can reach the box can read every feed. An address that acts
on something (a refresh, the caches, the television, a message on every display) wants a `POST` with the header
`X-Dashboard-Action`, which keeps out a web page from elsewhere that is open in somebody's browser. It does not
keep out a program on the same network. Keep a dashboard on a network you trust. A refresh and the caches also
take a plain `GET` from the box itself.

## What is new: `GET /api/manifest`

The page asks this every three seconds.

```json
{
  "deploy_version": "8c1f0a7be2d4",
  "server_start": "2031-03-14T09:00:00",
  "feeds": {
    "weather": {"version": "a41c09d2f6b7", "updated": "2031-03-14T09:20:11-04:00"},
    "victron": {"version": "77d0e3b15c90", "updated": "2031-03-14T09:20:05-04:00",
                "read": "2031-03-14T09:19:48"}
  }
}
```

- `version` changes only when the data does. The `ETag` covers the versions, so a request with
  `If-None-Match` is answered 304 while nothing is new.
- `updated` is when the feed was last fetched. A feed that hands on readings from another time also has
  `read`, when they are from, or `"stand_in": true`, for a fixed copy out of the configuration
  ([SPOOL_AND_LAYOUT.md](SPOOL_AND_LAYOUT.md#old-data)).
- `deploy_version` changes with a deploy. The page then loads itself again.

## One feed: `GET /api/feed/<name>`

```json
{"feed": "weather", "version": "a41c09d2f6b7", "updated": "2031-03-14T09:20:11-04:00",
 "source": {}, "data": {}}
```

`data` is what the panes draw. Most feeds also have a `card`: units, lines and ages
([FEED_CARDS.md](FEED_CARDS.md#what-the-page-gets)). 404: no such feed on this dashboard. 503: it has not been fetched yet. The
version is the `ETag`. The feeds are listed in [SPOOL_AND_LAYOUT.md](SPOOL_AND_LAYOUT.md#feeds).

## Fetch again: `POST /api/refresh`

| Query | What it does |
|---|---|
| none | The feeds that depend on the position: places, photos, the place's name |
| `feed=<name>` | That feed |
| `feed=layout` | Every layout, from the sources in the config |
| `feed=layout&source=static` | Every layout, hand-written. It stays until something else is asked for |
| `feed=layout.landscape&source=llm` | The layout for one shape of screen, from the model |

The answer comes at once and the work is done after it. 404: no such feed. Layouts asked for with a `source`
are made one after another, and one that is already waiting is not made twice.

## A message on every display

All of these want `X-Dashboard-Action: message`, and a JSON body of 4,096 bytes at most (32,768 for
`/api/message/write`).
[DASHBOARD_MCP.md](DASHBOARD_MCP.md) has more on what a message looks like.

| Request | What it does |
|---|---|
| `POST /api/message` `{"text": "Dinner!", "seconds": 60, "sender": "Robin", "person": true}` | Shows it. Only `text` is needed; without it, the message is taken away. `person` is false for a model's words |
| `POST /api/message/write` `{"about": "The day, in two sentences", "facts": "Rain at 3 PM", "seconds": 60, "sender": "Assistant"}` | Has the dashboard's model write one in sight. Only `about` is needed. The answer comes when it is over, within a minute: `outcome` (`whole`, `no-answer`, `empty`, `broken`, `too-long`, `taken-away`, `replaced`), `text`, `seconds`. 503: there is no model to ask |
| `POST /api/message/stream` `{"seconds": 60}` | Begins a message that is still being written, and answers with its `id` |
| `POST /api/message/stream` `{"id": "...", "more": "next words"}` | Adds to it |
| `POST /api/message/stream` `{"id": "...", "end": true}` | Ends it |

410 means that the message is gone: taken away, replaced or full. Stop sending.

`GET /api/message/events` is a stream (`text/event-stream`): the `message` feed's envelope, now and at each
change.

## A screen from a sentence

Only where `[asked-screen] enabled` is set; 404 otherwise. Both want `X-Dashboard-Action: screen`.
[DASHBOARD_MCP.md](DASHBOARD_MCP.md#a-screen-from-a-sentence) says what comes of it.

| Request | What it does |
|---|---|
| `POST /api/screen` `{"sentence": "Show me the forecast for the garden", "minutes": 20, "by": "Assistant", "display": 1, "wait": 30}` | Asks for a screen. Only `sentence` is needed. The answer comes when it stands or there is none, or after `wait` seconds (50 at most, 0 if left out): `id`, `state` (`working`, `standing`, `failed`, `over`), and what stands (`kind`, `title`, `frames`, `display`, `until`) or why nothing does (`says`, `why`). 503: there is no model to ask |
| `POST /api/screen` `{"id": "..."}` | Ends it. `id` may be left out: whichever there is |

`/api/screen/job` and `/api/screen/model` are the page's own, for the making of a new one
(`server/providers/asked_screen.py`, `frontend/src/lcars/asked/compose.ts`).

## The television

Only where `[tv-input]` or `[tv-cast]` is enabled; 404 elsewhere.

| Request | Header | What it does |
|---|---|---|
| `POST /api/tv-input?to=dashboard` or `previous` | `X-Dashboard-Action: tv-input` | Switches the TV to this box, or back. 409: no TV, or it is busy |
| `POST /api/tv-cast?tv=<id>&on=1` or `0` | `X-Dashboard-Action: tv-cast` | Starts or stops the mirror on one TV. `tv=all&on=0` stops all. 404: no such TV. 409: four are on already |

## A family's own pictures

`GET /api/immich-photo?id=<asset>` and `GET /api/immich-video?id=<asset>` pass on a picture or a video from
the Immich server in `secrets.conf`, because a browser cannot send Immich its key. Videos can be asked for in
parts (`Range`). Both are kept in `<spool>/immich-cache/`, up to `[immich] cache_max_mb` (4096); beyond that,
what was shown longest ago goes first.

## Empty the caches

- `POST /api/cache/clear`: what the caches around the providers hold (`memoryCache(...)` and the like in the
  config). `?provider=weather` for one type. The feeds are not touched.
- `POST /api/refresh-photos`: looks for new pictures for the places in the list. A picture for which nothing
  is found stays.

## Without the envelope

One feed's data by itself, for a page or a script that wants no more. New work reads `/api/feed/<name>`.

| Address | Feed | Before the first fetch |
|---|---|---|
| `/api/weather`, `/api/victron`, `/api/canvas`, `/api/school-calendar` | of the same name | 500 with an `error` |
| `/api/activities`, `/api/photos`, `/api/airstream-photos` | of the same name | An empty list |
| `/api/motion` | `motion` | Only `updated`, empty |
| `/api/gps` | `gps`, in the form of the router's own answer | No position |
| `/api/peplink` | `peplink` | Status `UNKNOWN` |
| `/api/nearby-place` | `nearby-place` | `place` is null |
| `/api/status` | Position, motion, where the search was made, and when three feeds were last fetched | |
| `/api/version` | `deploy_version` and `server_start` | |

A deployment's own feeds are answered this way too, at `/api/<their name>`.

## Errors

`{"error": "what went wrong"}` with the status that fits: 400 for a value that makes no sense, 403 without the
header above, 404, 409, 410, 413 for a body that is too long, 500 or 503 for data that is not there yet, 502
when the television did not do it.
