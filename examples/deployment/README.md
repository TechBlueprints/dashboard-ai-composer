# The smallest deployment

A clock and the weather for one fixed place. No keys and no model.

| File | What it is |
|---|---|
| `deploy-hosts` | Which config each host takes |
| `config/example/dashboard.conf` | The host's config: which providers, which layouts |
| `config/nginx/dashboards` | The nginx site: the built page, and `/api/` passed to the server |
| `layouts/example.landscape.json`, `example.portrait.json` | What the screen shows, for each way it can stand |

To use it:

1. Copy this folder to `deployment/` beside `deploy.sh` (git ignores it there), or
   anywhere else and name it in `DASHBOARD_DEPLOYMENT`.
2. In `deploy-hosts`, put your host's SSH name in place of `example-dashboard`.
3. On the host, write the place into `/etc/dashboard/secrets.conf`:

   ```ini
   [secrets]
   location.latitude = 51.4779
   location.longitude = -0.0015
   location.name = Greenwich
   ```

4. `DEPLOY_DRY_RUN=1 ./deploy.sh <host>` prints what would run on the host;
   `./deploy.sh <host>` does it.

From here: more panes are in `frontend/src/panes/catalog.json`, with the feeds each needs;
`docs/PROVIDERS.md` and `docs/CONFIGURATION.md` say how to turn a provider on. A deployment
can also bring panes, pages, feeds and looks of its own, in `frontend/` and `server/` folders
here (`docs/REGISTRY_AND_EXTENSIONS.md`).
