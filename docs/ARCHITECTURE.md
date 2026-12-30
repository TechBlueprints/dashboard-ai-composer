# Architecture

How a reading gets from its source to the screen, and where each part is. More on the spool and the
layouts is in [SPOOL_AND_LAYOUT.md](SPOOL_AND_LAYOUT.md), every address the server answers in
[API_REFERENCE.md](API_REFERENCE.md).

## From a source to the screen

```
 a source              a provider              a feed                  the page
 (a web service,  ──►  asks it and gives  ──►  asks the provider  ──►  asks what is new,
 a router, a map)      plain data, or None     when it is due and      fetches that, and
                                               keeps the answer        draws the layout
                                               on the disk
                       server/providers/       server/spool/           frontend/src/
```

1. **A provider** knows one source: its address, its key, its answer's shape. It returns plain data,
   or `None` when it has nothing.
2. **A feed** is one named piece of data for the page (`weather`, `gps`, `activities`), with a rule for
   when to fetch it again. The scheduler fetches it and writes it to the spool: one JSON file per feed,
   with a version that changes only when the data does.
3. **The HTTP server** (`server/dashboard_server.py`) hands out what is in the spool. No request waits
   for a source.
4. **The page** asks for the list of versions every three seconds and fetches the feeds that changed.
5. **A layout** is a feed too. It says which panes a screen shows and when, or which whole-screen look
   takes their place.

## Providers

There is one type of provider for each kind of data. What a type has to answer is in
`server/providers/interfaces.py`, the names are in `server/providers/registry.py`, and
[PROVIDERS.md](PROVIDERS.md) says what each one needs.

| Type | Gives | Section of `dashboard.conf` |
|---|---|---|
| `location` | Where the dashboard is | `[location]` |
| `weather` | Conditions now, the forecast | `[weather]` |
| `poi` | Places nearby | `[poi]` |
| `photo` | Pictures of a place, or a family's own | `[photo]` |
| `geocoding` | A name for a position, a position for a name | `[geocoding]` |
| `routing` | Driving times | `[routing]` |
| `hardware` | A router's and a power system's readings | `[hardware]` |
| `education` | Courses, grades, assignments, the district's calendar | `[education]` |
| `smarthome` | A child's screen time (no feed shows it; for a deployment's own) | `[circle]` |
| `llm` | A language model's answer | one section for each purpose, below |
| `layout` | Which panes a screen shows | `[layout]` |

`ProviderFactory` (`server/providers/factory.py`) builds them. It reads the name from the config, finds
the class in the registry, and gives it the keys and settings that the registry lists for it. A provider
whose key is missing is not built. A deployment can add its own without changing this code:
[REGISTRY_AND_EXTENSIONS.md](REGISTRY_AND_EXTENSIONS.md).

### What can be written in the config

```ini
[weather]
# A chain asks its sources in order and passes on the first answer
provider = weather-chain
sources = tempest, open-meteo

[geocoding]
# Any provider can be given a memory: how long an answer holds, and how long
# an old one may stand in when the source fails
provider = diskCache(geocoding-chain, time=24h, stale=168h)
sources = nominatim

[hardware]
# The end of a chain can be a fixed answer, from a section of its own
victron_provider = cache(victron-chain, time=5m, stale=168h)
victron_sources = victron, static(victron.fallback)

[victron.fallback]
data = {"batteries": [], "status": "offline"}
```

Two chains do more than pass on the first answer: `poi-chain` puts the places of all its sources
together, and `photo-chain` does the same where a list of pictures is asked for.

### Models

A model is asked for a purpose, and each purpose has its own section with the models to try, in order:

```ini
[poi-ai]
llms = openwebui(model: my-model, web_search: true), gemini(model: gemini-2.5-flash)
```

| Section | The model's work |
|---|---|
| `[poi-ai]` | Finds places the map does not have, and picks the good ones |
| `[description-expander]` | Words the places |
| `[family-filter]` | Takes out places that do not suit children |
| `[photo-caption]` | Captions a family's own photos (off unless `[poi] caption_photos` is on) |
| `[layout]` | Makes a layout, checked by rule before it is shown |
| `[message]` | Words a message for the displays, shown while it is written ([DASHBOARD_MCP.md](DASHBOARD_MCP.md#a-message-the-dashboards-model-writes)) |
| `[asked-screen]` | Chooses and makes a screen somebody asks for in a sentence, where that is turned on ([DASHBOARD_MCP.md](DASHBOARD_MCP.md#a-screen-from-a-sentence)) |

A purpose without an `llms` line uses `[llm] providers`. A model whose key is not in `secrets.conf` is not
asked. The dashboard works without any model: the list of places is shorter and plainer, and the layouts are
the hand-written ones. Every provider, feed and pane says whether it needs one
([REGISTRY_AND_EXTENSIONS.md](REGISTRY_AND_EXTENSIONS.md#every-part-says-whether-it-needs-a-model)).

What a model says is checked before it is shown: a place it names is looked up on the map, and a layout
has to fit the screen.

## What runs at the same time

- **The scheduler**, one thread. Every few seconds it looks which feeds are due and hands them to three
  workers. A slow search for places leaves two for the rest. Feeds that share a `serialize_group` wait for
  each other: the three that search around a position, and the layouts.
- **The motion manager**, on a dashboard that has a location. It asks for the position every few seconds
  and tells the scheduler when the vehicle has stopped, or has moved far enough for a new search.
- **The router's own reader**, where there is one.
- **A thread for each request.**

## When something fails

| What fails | What happens |
|---|---|
| One source of a chain | The next one is asked |
| All of them | The feed keeps its last answer and is tried again after a minute. The page says how old it is |
| The router's position | The last one stands for five minutes (`[thresholds] gps_hold_seconds`), so a tunnel is no stop. Then the chain's next source is believed |
| The internet | Feeds that need it wait five minutes between tries |
| The model | Places are listed without it, and fetched again once it answers. The hand-written layout is shown |
| The server | systemd starts it again. The spool is on the disk, so the page has everything but the position and the router's readings at once |
| The browser | The page starts with the data it had, from the browser's own store |

## Where things are

| Folder | What is in it |
|---|---|
| `server/providers/` | One folder for each type of provider; the registry, the factory, the caches |
| `server/spool/` | Feeds, the rules for when they are due, the scheduler, the store |
| `server/dashboard_server.py` | The HTTP server and the start of everything |
| `server/dashboard_mcp.py` | An MCP server, for an assistant that may change the screens ([DASHBOARD_MCP.md](DASHBOARD_MCP.md)) |
| `frontend/src/lib/` | Asking for the manifest and the feeds |
| `frontend/src/layout/` | Placing the panes on the screen |
| `frontend/src/panes/` | The panes, and `catalog.json`, which says what each one is for |
| `frontend/src/looks/`, `frontend/src/lcars/` | Whole-screen looks; LCARS is the one that is here |
| `frontend/src/deployment/` | Empty but for a guide: a deployment's own panes and pages are laid in here at the build |
| `config/common/` | Files for the box: systemd units, the kiosk's session, the firewall for the MCP server |
| `examples/deployment/` | The smallest deployment that works |

On a box:

| Path | What is in it |
|---|---|
| `/etc/dashboard/` | `dashboard.conf`, `secrets.conf`, `panes.json`, `layouts/` |
| `/var/cache/dashboard/` | The spool and what else can be fetched again |
| `/var/lib/dashboard-mcp/` | Layouts set through the MCP server |
| `/usr/local/bin/`, `/usr/local/lib/python3/` | The server |
| `/var/www/dashboards/app/` | The page |

## The composer and a deployment

This tree holds no home, no names and no addresses. What belongs to one household is a **deployment**, a
folder of its own: configs, layouts, the list of hosts, and any panes, feeds and pages nobody else needs.
`DASHBOARD_DEPLOYMENT` names it, and `deploy.sh` puts the two together
([examples/deployment](../examples/deployment/README.md)). A setting that only a deployment can know, such as
a router's address, has no default here.
