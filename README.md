# Dashboard AI Composer

A dashboard for a screen on the wall: a small server gathers what a household
wants to see, and a page lays it out. A language model can choose the layout
and find things nearby, and an assistant can change what is on the screen
through an MCP server. None of that is required: the smallest dashboard here
is a clock and the weather, with no keys and no model.

**Status: early.** It runs four dashboards in one household (a travel trailer,
a portable travel kit with a second display, a school dashboard and a camera
wall). It has not been set up by anyone else yet, so expect rough edges in
the setup notes. Names may still change.

## What is here

| Part | Where | What it does |
|---|---|---|
| The server | `server/` | Reads providers on a schedule and keeps each answer as a feed on disk, so the page never waits on a slow service. Python standard library only |
| Providers | `server/providers/` | Weather, location, places nearby, photos, maps and routing, power and router hardware, a school's learning system, a trip plan, language models |
| The page | `frontend/` | React. Draws panes from feeds; a packer works out the geometry from each pane's size limits, so nothing overlaps |
| Layouts | hand-written JSON, or made by a model | Say which panes show, how much each matters, what is grouped and what takes turns. Checked on the server before they are shown |
| The MCP server | `server/dashboard_mcp.py` | Lets an assistant read the layout, change it, set colours, show a message over the displays. Every change can be undone |
| Looks | `frontend/src/looks/`, `frontend/src/lcars/` | A whole-screen design in place of the packed panes. One is here: LCARS, drawn with [LCARS AI Composer](https://github.com/TechBlueprints/lcars-ai-composer). Another can be added without touching this code |
| Host files | `config/common/`, `deploy.sh` | A kiosk's systemd units, X session and browser start, and a deploy over one SSH connection |

## What needs a model

Every provider, feed and pane says which of three it is, with one sentence of
why, and a test fails when one does not:

- **procedural**: plain code. 39 of the 56 providers, 15 of the 18 feeds, 21 of the 24 panes.
- **inference recommended**: works without a model and is better with one.
- **inference required**: its whole content is a model's.

The table is [docs/inference.json](docs/inference.json). A model is reached
through a provider: an OpenAI-style endpoint (Open WebUI and what it fronts),
Gemini, or a command-line client.

## Try it

The tests (made and run on Python 3.14; Python 3.9 is too old):

```bash
cd server
python3 -m venv .venv && .venv/bin/pip install -r requirements-test.txt
.venv/bin/python -m pytest -q
```

The example, a clock and the weather, on this computer. The server, in one
terminal:

```bash
mkdir -p /tmp/dashboard
sed 's#/var/cache/dashboard#/tmp/dashboard#' examples/deployment/config/example/dashboard.conf > /tmp/dashboard/dashboard.conf
printf '[secrets]\nlocation.latitude = 51.4779\nlocation.longitude = -0.0015\nlocation.name = Greenwich\n' > /tmp/dashboard/secrets.conf
cd server
DASHBOARD_PORT=5099 DASHBOARD_CONFIG_FILE=/tmp/dashboard/dashboard.conf \
    DASHBOARD_SECRETS_FILE=/tmp/dashboard/secrets.conf python3 dashboard_server.py
```

The page, in another, at the address it prints (`npm ci` needs git: the LCARS
kit comes from its own repository):

```bash
cd frontend
npm ci
npm run dev
```

It reloads as you edit. `VITE_API_TARGET=http://<a dashboard>` points it at
another server's feeds; `npm run build` makes the page a host serves.

## Your own dashboard

What is yours stays out of this repository, in a deployment folder: which
hosts there are, each one's config, your layouts, and any panes, pages, feeds
or looks of your own. [examples/deployment](examples/deployment) is the
smallest one. Copy it and deploy:

```bash
cp -r examples/deployment deployment      # ignored by git: it is yours
DEPLOY_DRY_RUN=1 ./deploy.sh example-dashboard   # prints what would run on the host
./deploy.sh example-dashboard
```

`deploy.sh` reads `deployment/` beside it, or the folder named in
`DASHBOARD_DEPLOYMENT`. The host is a Debian machine you can reach as root
over SSH, with nginx and Python 3; [docs/hardware](docs/hardware) has two
worked setups of a kiosk. On a new host, take nginx's own page away first
(`rm /etc/nginx/sites-enabled/default`): two sites cannot both be the default.

Know what a deploy changes there: it replaces the server and the page (the
Python folders before stay in `/usr/local/lib/python3/.before` until the next
one) and the nginx site called `dashboards`, installs the server's systemd unit if the
host has none, and adds a `MaxStartups` line to the SSH server's config if
there is none. It stops with nothing changed if nginx refuses the site, and
fails if the server does not stay up. A host marked `host-setup-elsewhere` in
`deploy-hosts` keeps its own nginx site, unit and SSH config.

The dry run prints the archives too, as very long lines; `| cut -c1-150` makes
it readable.

**Who can reach it.** The server asks nobody who they are: whoever can reach
the host can read every feed, put a message on the screens and start a model
call. Keep it on a network you trust, and off the internet.

## Read more

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the parts fit
- [docs/SPOOL_AND_LAYOUT.md](docs/SPOOL_AND_LAYOUT.md): feeds on disk, layouts, the pane catalogue
- [docs/FEED_CARDS.md](docs/FEED_CARDS.md): what each reading is, its unit, and where it turns urgent
- [docs/PROVIDERS.md](docs/PROVIDERS.md) and [docs/CONFIGURATION.md](docs/CONFIGURATION.md): what there is and how to turn it on
- [docs/REGISTRY_AND_EXTENSIONS.md](docs/REGISTRY_AND_EXTENSIONS.md): adding a provider, a feed, a pane, a page or a look from outside
- [docs/DASHBOARD_MCP.md](docs/DASHBOARD_MCP.md): the MCP server
- [docs/ITINERARY.md](docs/ITINERARY.md): the trip plan file
- [docs/LIVE_MAP.md](docs/LIVE_MAP.md): the two maps the LCARS screens can draw
- [docs/TESTING.md](docs/TESTING.md)

## Things to know

- One part is written for a single place: the day's plan knows the four theme
  parks of the Walt Disney World Resort ([docs/ITINERARY.md](docs/ITINERARY.md)).
  Elsewhere it shows a plan without a park.
- The Google Photos provider reads a personal library through an unofficial
  client, since there is no official way to. It is optional, and using it is
  between you and that service's terms.
- Secrets live on the host in `/etc/dashboard/secrets.conf` and are never
  deployed from here ([docs/secrets.conf.example](docs/secrets.conf.example)).

## Licence

Apache License 2.0: [LICENSE](LICENSE), with [NOTICE](NOTICE) for what this
project is built with and the places and services it names.
