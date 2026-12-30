# Registry & Extensions

The provider system is designed so you can add or swap providers **without modifying the factory**.

The key pieces:

- **Registry**: maps `provider_type + provider_name` → `python.module.ClassName`
- **Secrets mapping**: maps provider constructor kwargs → secrets keys
- **Config mapping**: maps provider constructor kwargs → `dashboard.conf` keys

All of this is loaded from INI config files (most commonly `dashboard.conf`) and applied by `server/providers/registry.py`.

## Registry sections

### Register a provider class

```ini
[registry.weather]
my-weather = mypackage.weather.MyWeatherProvider
```

### Map required secrets into constructor kwargs

```ini
[secrets.weather.my-weather]
api_key = my-weather.api_key
endpoint = my-weather.endpoint
```

This means: when instantiating `weather/my-weather`, the factory will call:

- `secrets.get("my-weather.api_key")` and pass it as `api_key=...`
- `secrets.get("my-weather.endpoint")` and pass it as `endpoint=...`

### Map non-secret config into constructor kwargs

```ini
[config.weather.my-weather]
timeout = my-weather.timeout_s
units = my-weather.units
```

This means: read `dashboard.conf` keys:

- `my-weather.timeout_s`
- `my-weather.units`

and pass them to your provider as kwargs.

## End-to-end example: add a custom weather provider

### 1) Create the Python provider

Add a file like `server/providers/weather/my_weather.py`:

- It should implement the `WeatherProvider` interface (`server/providers/interfaces.py`)
- It carries an `INFERENCE` label, as every provider does ("Every part says whether it needs a
  model", below). Without one it is refused, and the log says so
- It should accept constructor kwargs you plan to map (e.g. `api_key`, `endpoint`, `timeout`, `units`)

```python
from providers.inference import label
from providers.interfaces import WeatherProvider


class MyWeatherProvider(WeatherProvider):
    INFERENCE = label("procedural", "My own station's readings, passed on as they are.")

    def __init__(self, api_key, endpoint, timeout=10, units="imperial"):
        self.api_key, self.endpoint, self.timeout, self.units = api_key, endpoint, timeout, units

    @property
    def name(self):
        return "my-weather"

    def get_current(self, lat=None, lon=None):
        ...   # a dictionary, or None when it cannot say: a chain then asks the next one

    def get_forecast(self, lat=None, lon=None, days=3):
        ...
```

### 2) Register + configure it in `dashboard.conf`

```ini
# Register the provider class
[registry.weather]
my-weather = providers.weather.my_weather.MyWeatherProvider

# Tell the weather type to use it
[weather]
provider = my-weather

# Non-secret config values
[my-weather]
timeout_s = 20
units = imperial
```

### 3) Map secrets + config into kwargs

```ini
[secrets.weather.my-weather]
api_key = my-weather.api_key
endpoint = my-weather.endpoint

[config.weather.my-weather]
timeout = my-weather.timeout_s
units = my-weather.units
```

### 4) Provide the secrets

In `secrets.conf`:

```ini
[secrets]
my-weather.api_key = YOUR_KEY
my-weather.endpoint = https://api.example.com
```

## What a deployment can add without editing this tree

| What | Where it goes | How it is found |
|---|---|---|
| A provider | Any Python module on the server's path | `[registry.<type>] name = module.Class` in `dashboard.conf`, as above |
| A feed | A Python module with `register_feeds(ctx, add)`, in a package under the deployment's `server/` | `[feeds] modules = my.module, another.module` in `dashboard.conf`. Each feed is also answered bare at `/api/<its name>` |
| A pane | `<name>.panes.tsx` and `<name>.catalog.json` in the deployment's `frontend/src/deployment/` | Built into the page and merged into the pane catalogue (`frontend/src/deployment/README.md`) |
| A page | `<name>.pages.tsx` in the same folder | Drawn at `/?mock=<its name>` |
| An LCARS screen for a dashboard of its own | `<name>.lcars.tsx`, in the same folder: `export const screens = { <dashboard name>: Component }` | A state with `"screen": "lcars"` on that dashboard is drawn by it (`frontend/src/deployment/README.md`, "An LCARS screen of its own") |
| A look (a whole-screen design in place of the packed panes; LCARS is the composer's own) | `<name>.looks.tsx` and a `"looks"` entry in `<name>.catalog.json`, in the same folder | A layout state asks for it with `"screen": "<its name>"`; its themes are checked by the server and offered by the MCP server's colours tool (`frontend/src/deployment/README.md`, "Looks") |
| Hosts, configs, layouts, an nginx site | The deployment folder (`DASHBOARD_DEPLOYMENT`; the top of `deploy.sh` lists it) | `deploy.sh <host>` |

A feed module:

```python
from pathlib import Path

from providers.inference import label

def register_feeds(ctx, add):
    add("pool-temperature", lambda: {"f": read_sensor()}, "time=5m",
        inference=label("procedural", "One reading from a sensor, passed on as it is."),
        card=Path(__file__).with_name("pool.card.json"))   # its units, lines and age: FEED_CARDS.md
```

What the second argument returns is the feed's data; or `(data, source)`, where `source` is a
dictionary kept beside the data, such as `{"provider": "pool"}`. `None`, or an error, means that it
failed: the feed keeps what it had and is asked again after `failure_backoff` seconds (60). To have
looked and found nothing is no failure: `raise NothingFound("no swimmers", again_in=900)` (from
`spool.feeds`) keeps it too, and says when to look again.

`add` takes the fields of `FeedSpec` (`persist`, `network_gate`, `serialize_group`,
`failure_backoff`). A feed with the name of one already registered is refused. A module that
cannot be loaded, or that raises, is logged and left out; the dashboard's own feeds still start.

## Every part says whether it needs a model

A provider class, a feed and a pane each carry a label, at one of three levels, with one sentence
of why (`server/providers/inference.py`; the levels are the LCARS kit's):

| Level | What it means |
|---|---|
| `procedural` | A program with the data in hand can fill it, and it comes out right every time. No model is needed. |
| `recommended` | A program can fill it and it works, but it is clearly better when a model chooses, words or looks over what it shows. |
| `required` | It says nothing sensible without a judgement that no program has: a model's, or a person's in its place. |

| Part | Where its label is | Without one |
|---|---|---|
| Provider class | `INFERENCE = {"level": ..., "why": ...}` on the class | The registry does not load it |
| Feed | `FEED_INFERENCE` in `server/spool/feeds.py`; a deployment's feed passes `inference=` to `add` | Not registered |
| Pane | `"inference": {"level": ..., "why": ...}` in its catalogue entry | A deployment's pane is refused, and the deploy stops |

All of them are gathered in `docs/inference.json` by `server/scripts/inference_table.py`. A test
fails when that file is stale, when a part has no label, or when a pane called `procedural` reads
a feed that is `required`.

## Settings with no default

A router's address, a school district's calendar and the like belong to the deployment. A class
names them in `REQUIRED_SETTINGS`, and the registry does not build it when one is not set:

| Provider | Needs |
|---|---|
| `hardware/peplink`, `location/peplink-gps` | `peplink.host`, `peplink.username` |
| `location/cell-tower` | `peplink.host`, `peplink.username` |
| `education/school-calendar` | `school_calendar.url` |

## Notes & gotchas

- **Chains vs non-chains**: names ending in `-chain` are treated specially (the factory passes `config=` and `secrets=` directly).
- **Missing secrets**: if a provider has a secrets mapping and any “required” kwarg is missing, registry instantiation returns `None` (so chains can fall back).
- **Static providers**: the registry supports a `static(...)` spec that returns fixed data (used for fallbacks like Victron snapshots).

## Related docs

- [FEED_CARDS.md](FEED_CARDS.md): what each field of a feed is, and the table of lines
- `docs/CONFIGURATION.md`
- `docs/PROVIDERS.md`

