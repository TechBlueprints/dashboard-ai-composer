# Configuration & Secrets

This repo uses two configuration sources at runtime:

- **`dashboard.conf`**: non-secret configuration (provider selection, polling intervals, thresholds, hostnames/IPs).
  A deploy writes it.
- **`secrets.conf`**: credentials (API keys, tokens, passwords). Written by hand on the box; a deploy leaves it alone.

The server entrypoint is `server/dashboard_server.py`.

## Where the server reads config from

By default the server uses:

- `DASHBOARD_CONFIG_FILE` (default: `/etc/dashboard/dashboard.conf`)
- `DASHBOARD_SECRETS_FILE` (default: `/etc/dashboard/secrets.conf`)

### Secrets precedence

Secrets are loaded as a chain:

1. **Environment variables** via `EnvSecretsProvider` (prefix `DASHBOARD_...`)
2. **`/etc/dashboard/secrets.conf`**, or the file `DASHBOARD_SECRETS_FILE` names

## Secrets file format

The secrets file is a single INI section:

```ini
[secrets]
openwebui.endpoint = https://your-openwebui.example.com/api/chat/completions
openwebui.token = sk-xxxxx
peplink.password = xxxxx
tempest.token = xxxxx
tempest.station_id = 12345
```

Key naming is `provider.key`. A percent sign may be written once or twice (`%%`), here and in `dashboard.conf`.

### Environment variable mapping

`provider.key` becomes:

- `DASHBOARD_<PROVIDER>_<KEY>` (uppercased, `.` and `-` become `_`)

Examples:

- `flickr.key` → `DASHBOARD_FLICKR_KEY`
- `openwebui.token` → `DASHBOARD_OPENWEBUI_TOKEN`

## Provider selection in `dashboard.conf`

The provider factory reads provider names from these keys:

- `weather.provider`
- `poi.provider`
- `photo.provider`
- `geocoding.provider`
- `routing.provider`
- `llm.provider`
- `location.provider`

Chains are configured with `sources = ...` in the same section, e.g.:

```ini
[weather]
provider = weather-chain
sources = tempest, open-meteo
```

## Settings a deployment gives, with no default in the server

| Key in `dashboard.conf` | What it is | Without it |
|---|---|---|
| `[dashboard] family_name` | The welcome pane's greeting: "<family_name> Family!" | No greeting line |
| `[camera-wall] default_cameras` | The cameras the camera wall shows while nobody is moving, comma-separated | An empty wall until somebody moves |
| `[peplink] host`, `username` | The router's address and login (the password is a secret) | No router status, GPS or cell-tower location |
| `[school_calendar] url` | The district's calendar events API | No school-calendar feed |
| `[poi] travellers`, `children_ages` | Who the AI looks for places for: "a family of four", "9-12" | "a family with children", no ages |
| `[poi] travel_style` | How they travel, such as "staying at a hotel": the AI repeats it | "on a trip" |
| `[family-filter] blocked_words` | Names or words, comma-separated, that drop a place from the board beside the built-in list: the adult venues of your own area, for instance | Only the built-in list, which knows national chains |
| `[overpass] servers` | The OpenStreetMap search servers (Overpass) to ask for places, comma-separated, one after the other. Each one asked is told the position | Two public ones (`server/providers/overpass.py`) |
| `[server] bind` | The address the server answers on. `0.0.0.0` lets the network past nginx | `127.0.0.1`, for nginx on the same box |
| `[lines] <name>` | Your own line for a kind of reading, such as `grade = concern < 80, warning < 70` ([FEED_CARDS.md](FEED_CARDS.md#the-table-of-lines)) | The table `server/providers/lines.json` |
| `[asked-screen] enabled` | `true`: a screen can be asked for in a sentence ([DASHBOARD_MCP.md](DASHBOARD_MCP.md#a-screen-from-a-sentence)) | Off: no such request, tool or feed |
| `[asked-screen] minutes` | How long such a screen stands when nobody says, 1 to 720 | 60 |
| `[asked-screen] llms` | The models for it, as for any purpose | `[llm] providers` |
| `[asked-screen] records_dir` | Where what was asked and answered is written down | `asked-screens` in `[paths] cache_dir` |
| `[feeds] modules` | Python modules that add the deployment's own feeds (`docs/REGISTRY_AND_EXTENSIONS.md`) | Only the server's own feeds |

The camera wall's pictures come from Frigate, through the same site as the page. Its nginx needs two more
addresses (what is asked of each: `frontend/src/lib/cameraWall.ts`):

```nginx
map $http_upgrade $connection_upgrade { default upgrade; '' close; }   # outside of the server block

location /frigate/ {   # who is moving: a websocket
    proxy_pass http://frigate.example:5000/;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
}
location /go2rtc/ {    # the pictures: Frigate's go2rtc, a stream named <camera>_wall for each camera
    proxy_pass http://frigate.example:1984/;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
}
```

## Cache wrappers in provider specs

Some `*.provider` fields can wrap providers:

```ini
[weather]
provider = memoryCache(weather-chain, time=15m)
```

Supported wrappers include: `memoryCache`, `diskCache`, `tieredCache`, `cache`, `cached`.

## The keys

Every key the server reads, with what it is for: [secrets.conf.example](secrets.conf.example). A test
compares that file with the code.

## On your own machine

Name both files, and keep the secrets outside of any repository:

```bash
cd server
DASHBOARD_CONFIG_FILE=/path/to/dashboard.conf DASHBOARD_SECRETS_FILE=/path/to/secrets.conf \
    python3 dashboard_server.py
```

