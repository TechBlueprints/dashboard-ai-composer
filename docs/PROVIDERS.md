# Providers Reference

This repo uses a **provider registry + factory** so dashboards can select and compose implementations via config, without changing Python code.

This document is a **reference**: what provider types exist, which concrete providers ship in this repo, what each one needs (secrets/config), and the data shape you should expect back.

## Quick mental model

- **Provider type**: a category (e.g. `weather`, `poi`, `llm`, `location`).
- **Provider name**: an implementation registered under a type (e.g. `tempest`, `open-meteo`, `osm`, `openwebui`).
- **Chain providers**: names ending in `-chain` are fallback chains (e.g. `weather-chain`), configured with `sources = ...`.
- **Card**: what each field of a feed is, its unit, and how old it may be: `<feed>.card.json` beside the provider ([FEED_CARDS.md](FEED_CARDS.md)).
- **Wrappers**: some provider specs can be wrapped (e.g. `cache(victron-chain, time=5m, stale=168h)`).

## Provider types

These are the provider types used by the factory:

- **`weather`**: current conditions + forecast (`get_all(lat, lon)`).
- **`poi`**: POI discovery + enrichment (`search(lat, lon, category, ...)`).
- **`photo`**: image lookup (`search(...)`, `search_multiple(...)`).
- **`geocoding`**: `geocode(...)` + `reverse_geocode(lat, lon)`.
- **`routing`**: drive-time calculations (`get_drive_times_batch(...)`).
- **`llm`**: text/JSON completions (`complete(...)`, `complete_json(...)`).
- **`location`**: current location (`get_location()`).
- **`hardware`**: device status (`get_status()`).
- **`education`**: LMS + school calendar (`get_dashboard_data()`).
- **`smarthome`**: optional (Circle) device/profile data.

## Built-in providers (shipped in code)

The default registry is defined in `server/providers/registry.py`.

### Weather

- **`weather-chain`**: fallback chain.
  - **Config**: `[weather] provider = weather-chain` and `[weather] sources = tempest, open-meteo`
- **`tempest`**: WeatherFlow Tempest station.
  - **Secrets** (canonical): `tempest.token`, `tempest.station_id`
  - **Returns**: `{"current_conditions": {...}, "forecast": {...}, "source": "tempest"}`
- **`open-meteo`**: Open-Meteo forecast/current by lat/lon.
  - **Secrets**: none

### Location

- **`location-chain`**: fallback chain.
  - **Config**: `[location] provider = location-chain`, `[location] sources = peplink-gps, cell-tower, manual, ip-geolocation`
- **`peplink-gps`**: GPS via Peplink router.
  - **Config**: `[peplink] host`, `username`. **Secret**: `peplink.password`
  - **Returns**: dict containing `lat`, `lon`, `accuracy`, `source`, plus provider-specific metadata.
- **`cell-tower`**: derives location from Peplink cell tower info + Google geolocation.
  - **Config**: `[peplink] host`, `username`. **Secrets**: `peplink.password`, `google.search_key`
- **`manual`**: fixed location.
  - **Secrets**: `location.latitude`, `location.longitude`, optional `location.name`, `location.sub` and
    `location.until` (the last day it counts, `YYYY-MM-DD`)
- **`itinerary`**: tonight's hotel from the trip itinerary file.
  - **Config**: `[itinerary] file = /etc/dashboard/itinerary.json`
- **`ip-geolocation`**: IP-based rough location. Put it last: it asks ip-api.com over plain HTTP, which is
  all that service offers for free, so somebody on the way there could answer with another place.
  - **Secrets**: none

### POI (places)

- **`poi-chain`**: the places of all its sources together, each once.
  - **Config**: `[poi] provider = poi-chain`, `[poi] sources = osm, wikipedia`
- **`family-friendly`**: the `configurable` one below, and then two filters: a fixed list of words, and the
  `[family-filter]` model. `[poi] children_ages` tells the model how old the children are, and
  `[family-filter] blocked_words` adds the names in your own area to the list.
- **`configurable`**: “full pipeline” POI provider (discovery + enrichment + optional LLM).
  - **Config**: `[poi] provider = configurable` and configure:
    - `poi.sources = ...` (discovery providers)
    - `poi.travellers`, `poi.children_ages`, `poi.travel_style` (who the model looks for places for:
      [CONFIGURATION.md](CONFIGURATION.md))
    - `poi.llm = ...` (LLM provider name, usually `llm-chain`)
    - `geocoding.provider = ...`
    - `routing.provider = ...`
- **Discovery providers**:
  - **`osm`**: OSM Overpass-based discovery (no secrets). Which servers are asked: `[overpass] servers`
  - **`wikipedia`**: geotagged articles (no secrets). It is asked only for a kind of place marked
    `"wikipedia": True` in `POI_CATEGORIES` (`providers/poi/base.py`), and none is as shipped: a third of the
    articles near a place are of towns, schools and offices, and nothing sorts those out yet
  - **`foursquare`**: Foursquare Places (secret: `foursquare.key`)
  - **`opentripmap`**: OpenTripMap (secret: `opentripmap.key`)
  - **`google-places`**: Google Places (secret: `google.search_key`)
  - **`cursor`**: Cursor Agent CLI POI discovery (secret: `cursor.auth_token`)
- **LLM-assisted provider**:
  - **`llm`**: generates POIs via LLM (requires configured `llm` provider)
- **`immich`**: personal-photo "memory" POIs — see below.

#### `immich` (personal-photo memory POIs)

Turns geotagged photos from a self-hosted [Immich](https://immich.app) instance (one account
for each family member) into POIs to revisit — a photo you took at a
place becomes a place pin with that photo attached. It runs **two CLIP smart-search calls per
account key** (people + landscapes; results merged and de-duplicated by asset id), keeps
assets taken within the search radius of the current location (every asset carries EXIF
lat/lon), and sets `category="memory"`.

- **Not a category-chain source.** It's interleaved ~every-other into the activities list
  by `server/spool/feeds.py` (in `_make_activities_fetch`, after distance filtering), and it
  **bypasses the LLM discovery/ranking/enrichment path** — these are already curated by being
  your photos. It's drive-time + distance filtered like the standard POIs.
- **Photos** are served via a `dashboard_server` proxy route **`/api/immich-photo?id=<assetId>`**
  (Immich thumbnails need an `x-api-key`, which can't be set from an `<img>`). The provider
  pre-sets `photo_url` to that route, which also makes it survive the photo-fetch pass. The
  proxy caches thumbnails under `SPOOL_DIR/immich-cache/`.
- **Live photos**: a live or motion photo (for example a Pixel `.MP.jpg`) also carries
  `video_url`, served by **`/api/immich-video?id=<assetId>`** (Immich's playback stream, cached
  as mp4, with HTTP Range support). The POI spotlight plays it: still during the card's
  fade-in, three plays, then back to the still. The welcome banner stays static.
- **Place names and descriptions**: `feeds._name_memory_tiles` renames each tile to the nearest
  named OSM place (business, school, park…) within `poi.memory_name_match_feet` of the photo
  (default 1000; 0 disables), using one batched Overpass query per build. Parking lots, lockers,
  laundries, banks, restrooms, smoking areas and information signs are passed over
  (`_MEMORY_DULL_TAGS`). Renamed tiles then get a description from the POI pipeline's LLM expander. Tiles with no match are named after the
  Disney park they are in, anywhere else by our own reverse geocoder. If that query fails, a tile
  that is still in the last list keeps its name and description from there. Immich's EXIF
  `city` is never shown: it comes from GeoNames' nearest populated place and mislabels whole
  neighborhoods.
- **Captions** (optional): with `[poi] caption_photos = true` and a `[photo-caption] llms` line,
  `feeds._caption_memory_tiles` sends each photo (Immich's preview JPEG) to that model together with the
  notes on its place (the name, the OSM tag, the park, the expander's description), and the answer replaces
  the tile's description: one caption of what the photo shows and what the place is, 28 words at most and
  cut to 210 characters at a sentence end (`providers/poi/photo_caption.py`). The packed panes show it; the
  LCARS screens put no words under a family photo, only who took it. Each photo is captioned once and
  kept in `photo-captions.json` in the cache directory, which a deploy does not clear. A search captions new
  photos two at a time for at most `poi.photo_caption_budget_seconds` (default 300;
  `poi.photo_caption_workers`, default 2); the rest keep their place description until the next search.
  Family photos shown while a search runs use the captions already kept. A photo is sent only to a provider
  that declares `supports_images` (OpenWebUI, the household's own server), never to Gemini or another
  outside service, whatever the `llms` line names. People are described, not named.
- **Photo credit**: `photo_source` is the Immich profile name of the photo's owner (one
  `/users/me` call per key), so tiles read "📷 Robin" rather than "immich".
- **Secrets**: `immich.endpoint` (the server's address, such as
  `https://immich.example`) and `immich.token`: **every family member's API key,
  comma-separated**. Immich's search returns only the calling key's own assets (partner-shared
  photos are invisible to it).
  The proxies try each key in turn. The provider auto-disables if the token is absent.
- **Enable**: `[poi] enable_photo_poi = true`. Optional `[poi] photo_poi_limit` (default 40).
- **The photo wall** (optional): `[poi] photo_wall_limit = N` adds a feed of its own, `area-photos`,
  for a screen that shows photos and little else (the LCARS board on a second display). It takes up to N
  photos from the same pool by the same selection, today's park first, mixed into one order for the day.
  The feed streams (`spool/area_photos.py`): the fetch lists the photos at once, each under a quick name
  (its Disney park, or "Family photo"); a thread then names them from the map a dozen at a time, in the
  order the screen shows them, and writes the feed again about every 30 s. `pending` counts the photos
  still to name; a list a restart left unfinished is taken up again. These photos have no captions and no
  `description`. Each carries `ratio` (its width over its height, from EXIF), so the screen can fit
  photos to cards of several shapes. Policy `[spool] area_photos`, default
  `time=12h, distance=1mi, motion=stopped, daily=true`. A thousand photos are listed in under a minute.
- **While a search runs** (optional): with `[poi] fill_during_search = true` the
  first search in a new place shows these photos until its list is complete, and a later search
  keeps the last list on screen until the new one is. The stand-in is marked `source.partial`
  and is never written to disk.
- **Config** (`[immich]` keys): `immich.max_radius_km` (default 40), `immich.people_terms`,
  `immich.landscape_terms`, `immich.people_limit`, `immich.landscape_limit`.
- **Fixed photo area** (optional, for a long stay such as a resort): `immich.area_latitude`,
  `immich.area_longitude` and `immich.area_radius_miles` define one circle. While the dashboard's
  location is inside it, the pool is every geotagged photo in the circle, and
  `thresholds.max_osm_radius`, `immich.max_radius_km`, `thresholds.max_drive_time` and
  `thresholds.max_activity_distance` do not drop any of them. The pool is then listed with
  Immich's metadata search (all photos in the current state) rather than the two CLIP searches,
  so the `people_*` and `landscape_*` settings apply only if that listing returns nothing. Tiles
  still show distance and drive time from the dashboard. Outside the circle, or if a key is
  missing or invalid, the normal range rules apply.
- **Photos with people** (optional): `immich.people_ratio = 4` shows four photos with people in
  them for each one without, evenly mixed, as far as there are any. "People" is Immich's face
  recognition under the `immich.family_match` rules, so a person seen from behind does not count.
  Only the owner's key is told about the faces in a photo; a photo counts if any key's listing has
  them. A place nearby also takes the nearest photo with people before a nearer one without.
  Inside the fixed photo area the listing says who is in a photo. Anywhere else each photo in range is
  asked for by itself (`GET /assets/{id}`), newest first, eight at a time and for 20 seconds at most in one
  search; an answer is kept for a day, and a photo with none yet counts as one without people.
  0 (the default) is no preference and asks nothing.
- **Today's park first** (a Walt Disney World part: it knows that resort's four parks and no
  other place, and does nothing anywhere else; only inside the fixed photo area): `itinerary.file` is the path of the
  travel itinerary, for example `/etc/dashboard/itinerary.json`. When its entry for today names a
  Disney World park in `park`, 60% of the memory tiles come from that park and lead the list, and
  the rest of the area follows. POIs in that park with a personal photo lead the standard POIs.
  A day in several parks has an ordered list in `parks` (same wording), used instead of `park`;
  each park gets half the tiles of the one before it, within the 60%. With no file, a broken file, or no park today, nothing is favoured.
  "Today" is the host's local date, so its timezone must be right; the activities feed rebuilds
  when the date changes (`daily=true` in its refresh policy; keep it if you override
  `spool.activities`). Park areas and the lookup are in `server/providers/poi/parks.py`.
- **Featureless-photo filter**: near-uniform photos (blank walls, solid colors, accidental
  shots) are dropped using the thumbhash detail score (l+p+q AC scales) — free, no extra fetch.
  Tune with `immich.min_detail` (default 0.07; 0 disables).
- **Recency**: picks are weighted toward recent photos via exponential decay — a photo's
  weight halves every `immich.recency_half_life` years (default 2.0), then the count is sampled
  proportional to weight, so most tiles are recent with a naturally thinning tail of older ones
  (each tile labeled with its year). Smaller half-life = more recent-heavy. `immich.dedup_km`
  (default 0.25) drops near-duplicate spots, keeping the newest photo at each location. The
  distribution adapts to the library: at a place with only old photos it shows those.
- **Family first**: standard POIs that picked up a personal photo (in `_attach_memory_photos`)
  are places we've been; `feeds._prefer_family_photos` asks Immich (`GET /assets/{id}`, the
  `people` list from face recognition) which of those photos have the family in them and
  orders the list: family-photo POIs, then other personal-photo POIs, then the rest, each group
  in its original relevance order. `poi.family_photos_first = false` disables it.
  `immich.family_match`: `faces` (default: any detected face counts) or `named` (only people
  given a name in Immich);
  `immich.family_names` (comma-separated) limits it to those names. Photo-less POIs are kept
  (subject to `poi.require_photo`).
- **Family photos only** (optional): with `[poi] family_photos_only = true` a place is listed only where one
  of our own photos pictures it (`memory_photo`), and `fetch_photos_for_activities` is not
  called, so no picture comes from Flickr, Wikimedia or the map. The memory tiles are listed as
  before. The list is written once, when it is complete, never as found.
- **Try it**: `cd server && PYTHONPATH=. python3 scripts/trial_immich_poi.py --lat 44.46 --lon -110.83`
  (Old Faithful).

### Photos

- **`photo-chain`**: fallback chain.
  - **Config**: `[photo] provider = photo-chain`, `[photo] sources = flickr, google-places, wikimedia, unsplash`
- **`flickr`**: Flickr search (secret: `flickr.key`). `[flickr] radius_tight` and `radius_wide` say how far
  around the place to look, in km (0.15 and 1.0; the wide one is for parks and nature). Far from a city
  that finds almost nothing: try 2.0 and 6.0. The name has to match as well, so a wider search stays on the subject
- **`wikimedia`**: Wikimedia Commons (no secrets)
  - The picture of one place is a file taken within 2 km of it with its name in the title, or within
    300 m; else there is none.
- **`unsplash`**: Unsplash (secrets: `unsplash.key`)
- **`google-places`**: Places photos (secret: `google.search_key`)
- **`yelp`**: extracts photo URLs already cached in POI data — no API calls, no secrets
  (the Yelp Fusion POI provider itself was retired 2026-07; see `server/providers/inactive/`)
- **`google-photos`**: searches your **personal** Google Photos libraries for photos
  taken near a POI, then geo-filters to the POI. See below.
- **`immich`**: the family's own photos of the Airstream, for the welcome banner
  (`[photo] airstream_sources = immich, wikimedia`; wikimedia is the fallback when Immich is
  down or unconfigured). One CLIP smart search per account key, interleaved across accounts
  and de-duplicated; returns `{url, source, video_url?}` with `source` set to the owner's
  name. It uses its own query and ignores the caller's query and location. Secrets as for the
  `immich` POI provider. Config (`[photo]`): `airstream_query` (default
  `airstream outside shiny silver RV Camping`), `airstream_taken_after` (such as
  `2031-03-14T00:00:00.000Z`: the day the trailer was bought, because what the search finds in
  older pictures is other silver things; not set, all count),
  `airstream_size` (per-key results, default 20), `airstream_max_video_seconds` (default 60;
  longer videos are dropped).

#### `google-photos` (personal library)

Since Google removed the Photos Library API read scopes (April 2025), there is no
official API to read your own library. This provider instead wraps
[`gpwc`](https://github.com/xob0t/google_photos_web_client) (MIT), a maintained
unofficial client for Google Photos' web interface. It runs Google's own
search per account, returns per-item GPS + FIFE thumbnail URLs, then keeps only photos
within `max_radius_km` of the POI (items without GPS — screenshots, scans, receipts —
are dropped when a POI location is supplied).

- **Requires Python 3.10+** (gpwc uses `match`/`case`). On older interpreters the
  provider imports but reports itself unavailable, so the chain keeps working.
  Install on the host that builds the spool: `pip install -r server/requirements-google-photos.txt`.
- **Auth**: a Netscape `cookies.txt` exported from a browser logged into Google Photos
  (extension "Get cookies.txt LOCALLY"). One file can hold several accounts via Google's
  account switcher; select each by index (the `N` in `photos.google.com/u/N/`).
  Cookies are less durable than a token and need periodic re-export. This uses an
  **undocumented** API and technically violates Google's ToS — use at your own risk on
  personal accounts.
- **Secrets**: `google-photos.cookies_file` — path to the cookies file (or a
  comma-separated list of files; an entry may pin an index with `path@N`).
- **Config**:
  - `google-photos.accounts` — comma-separated indices for a single multi-login
    cookies file, e.g. `0,1,2,3,4` (default `0`).
  - `google-photos.max_radius_km` (default `25`), `max_edge` (rendition px, default `1600`),
    `exclude_archived` (default `true`), `exclude_videos` (default `true`),
    `require_geo` (default `true`), `max_pages` (default `1`).
- **Personal photo on a matching POI**: if an OSM/LLM POI sits within a **category-aware
  radius** of one of your geotagged personal photos, that photo is used as the POI's image
  (personal wins over the flickr/wikimedia/reference chain), and it's reserved so it isn't
  also shown as its own memory tile. The radius reflects how big the category tends to be —
  restaurant 500 ft, unique 600, museum/kids 1200, outdoor 2500 (OSM stores one node at a
  park's centroid, but you shot the photo somewhere inside it). Override per category with
  `poi.memory_photo_match_feet.<category>`; set `poi.memory_photo_match_feet = 0` to disable.
- **Not in the default chain.** Add it explicitly, e.g.
  `[photo] poi_sources = google-photos, flickr, wikimedia`.
- **Try it**: `cd server && PYTHONPATH=. python3 scripts/trial_google_photos.py
  --cookies ~/gp.cookies --accounts 0,1 --query "Yellowstone" --lat 44.428 --lon -110.588`.
  Add `--raw` to dump raw items and calibrate coordinate ordering on real data.

### Layout (UI pane arrangement)

- **`layout-chain`**: fallback chain over layout backends.
  - **Config**: `[layout] provider = layout-chain`, `[layout] sources = llm, static`
- **`llm`**: LLM designs a `layout/v2` document from the pane catalog + live feed
  availability; schema-validated with one repair round. LLM chain from
  `[layout] llms = ...` (purpose `layout`).
- **`static`**: hand-written layouts from `/etc/dashboard/layouts/<dashboard>.<formfactor>.json`
  (in the repository: the deployment's `layouts/`). Offline fallback and the LLM's few-shot example.
- Layouts are spooled as `layout.<formfactor>` feeds. See `docs/SPOOL_AND_LAYOUT.md`.

### Geocoding

- **`geocoding-chain`**: fallback chain (commonly `nominatim, google-places`)
- **`nominatim`**: OSM Nominatim (no secrets)
- **`google-places`**: Places geocoding (secret: `google.search_key`)

### Routing

- **`routing-chain`**: fallback chain
- **`osrm`**: OSRM drive times (no secrets)

### LLM

- **`llm-chain`**: fallback chain, configured per-purpose using `purpose` sections like `[poi-ai]`, `[dungeon-master]`.
- **`openwebui`**: OpenAI-compatible chat completions endpoint.
  - **Secrets**: `openwebui.endpoint`, `openwebui.token`
  - **Config**: model is typically selected per-use via `openwebui(model: mistral:latest)` in `llms = ...`
  - **Spec options**: `web_search: true` (OpenWebUI server-side search); `reasoning: low|medium|high|xhigh` (thinking budget sent as `reasoning_effort`; unset = field not sent, and the backend decides; other values are dropped); `max_tokens: <n>` (output cap, trace + answer; default 12000); `timeout: <s>` (per-call timeout floor for the purpose — set it with a large `max_tokens`, generation runs ~35 tokens/s)
  - It can also give its answer in pieces while the model writes (`stream()`). The others give it whole
- **`openai`**: OpenAI API (secrets: `openai.key`)
- **`gemini`**: Google Gemini API (secrets: `gemini.key`)
- **`claude-cli`**: Claude Code CLI (`claude -p`; secrets: `claude.oauth_token`)
- **`cursor-cli`**: Cursor Agent CLI (`agent -p`; secret: `cursor.auth_token`)
- **`open-webui`** is another name for `openwebui`

### Hardware

- **`peplink`**: router status polling
  - **Config**: `[peplink] host`, `username`. **Secret**: `peplink.password`
  - The router's certificate is its own and is not checked, here and in the two location providers that ask
    it: the password is safe on a network you trust, not on one you share.
- **`victron`**: Victron VRM cloud API
  - **Secrets**: `victron.token`, `victron.installation_id`
- **`victron-chain`**: hardware chain (used with caching + `static(...)` fallback in some configs)
- **`cast`** (`server/providers/hardware/cast.py`): not a provider in a chain. It mirrors the
  box's second display on Google Cast TVs, up to four at once, and is its own feed (`tv-cast`)
  and endpoint (`POST /api/tv-cast`).
  - **Config** (`[tv-cast]`): `enabled` (default `false`), `card` (the graphics card the
    second display is on, default `/dev/dri/card1`), `tvs` (a fixed list,
    `Name=address[:port], ...`, instead of looking for TVs), `interface` (list only TVs
    announced on this interface), `frame_rate` (default 30), `megabits` (default 8, to each
    TV). It keeps which TVs were on in `<paths.cache_dir>/tv-cast.json`.
  - **Secrets**: none. Pairing with a hotel's guest casting is done by a person on the
    hotel's page, never by the dashboard.
  - **Needs**: `ffmpeg` with `kmsgrab` and `h264_vaapi`, a display on that card, OpenSSL 3
    (`libcrypto`), and `avahi-browse` unless `tvs` is set.
  - **Try it**: `server/scripts/cast_test.py` sends one TV a test pattern from a laptop and
    prints what the TV answers. It has never been run against a real TV.

### Education

- **`canvas`**: Canvas LMS
  - **Secrets**: `canvas.domain`, `canvas.token`
  - **Config**: optional `canvas.hidden_courses` (see registry config mapping)
- **`school-calendar`**: school calendar provider
  - **Config**: `[school_calendar] url`, the district's calendar events API

### SmartHome

- **`circle`**: Circle cloud API
  - **Secrets**: `circle.username`, `circle.password`; optional `circle.device_id`, `circle.admin_token`,
    and `circle.aura_public_key` (needed only for an account on Circle's Aura backend)
  - **Config**: optional `circle.auth_method`: `auto` (default), `cognito` or `aura`. Accounts from before
    Circle's Aura migration sign in on AWS Cognito; `auto` finds out which backend knows the account.
  - After a rejected sign-in the provider waits 15 minutes before the next one, so a wrong password
    cannot lock the account. Until then it has no data; the reason is in the server log, on a line starting
    `[Circle]`.
  - No feed and no address of the server passes it on: a child's screen time is not for everyone on the
    network. It is here for a deployment's own feed or script.

## Cache wrapper syntax (provider specs)

Provider specs can be wrapped with a caching layer via the provider factory:

Examples:

- `cache(victron-chain, time=5m, stale=168h)`
- `memoryCache(weather-chain, time=15m)`
- `diskCache(geocoding-chain, time=24h, path=/var/cache/dashboard/providers)`

Supported wrapper names (case-insensitive): `memoryCache`, `diskCache`, `tieredCache`, `cache`, `cached`.

Common policies:

- **`time=15m|1h|24h`**: TTL
- **`distance=5mi`**: expire when anchor moves
- **`motion=stopped`**: expire only when stopped
- **`stale=168h`**: serve stale data on upstream errors (stale-while-error)

## Adding a new provider (summary)

If you want a complete example, see `docs/REGISTRY_AND_EXTENSIONS.md`.

At a high level:

- Add a Python class under `server/providers/<type>/...py`
- Register it under `[registry.<type>]` in `dashboard.conf`
- Map required secrets via `[secrets.<type>.<name>]` and/or config keys via `[config.<type>.<name>]`

