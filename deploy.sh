#!/usr/bin/env bash
# deploy.sh — push server + frontend to a dashboard in one SSH session.
#
# Usage:
#   ./deploy.sh [host]          # default host: dashboard
#   ./deploy.sh <host> <path to a dashboard.conf>
#   DEPLOY_DRY_RUN=1 ./deploy.sh <host>    # print what would run on the host
#
# What is deployed is this tree and a deployment folder, named in
# DASHBOARD_DEPLOYMENT (default: deployment/ beside this script):
#
#   deploy-hosts              which config each host takes (below)
#   config/.../dashboard.conf the hosts' configs
#   config/nginx/dashboards   the nginx site
#   layouts/*.json            the hand-written layouts, all shipped
#   frontend/                 its own panes and pages, laid over frontend/
#                             when the page is built (stage-frontend.sh)
#   server/<package>/         its own Python packages, shipped beside
#                             providers/ and spool/ (tests/ and scripts/ are not)
#
# Every part of it is optional but a config for the host.
#
# All file transfers and the service restart happen in a single SSH
# connection, so fail2ban never sees more than one auth event per deploy.
# The React build and the Python tree (providers + spool) are shipped as
# embedded base64 tarballs for the same reason — and so a fresh host gets
# the complete tree, not just the files that changed recently.

set -euo pipefail
# macOS tar would otherwise add ._* AppleDouble sidecars (resource forks)
# to the tarballs; one shipped as providers/poi/._place_parser.py.
export COPYFILE_DISABLE=1

HOST="${1:-dashboard}"
REMOTE_PY_ROOT="/usr/local/lib/python3"
REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVER_DIR="$REPO_DIR/server"
FRONTEND_DIR="$REPO_DIR/frontend"
DEPLOYMENT_DIR="${DASHBOARD_DEPLOYMENT:-$REPO_DIR/deployment}"
[ -d "$DEPLOYMENT_DIR" ] && DEPLOYMENT_DIR="$(cd "$DEPLOYMENT_DIR" && pwd)"
LAYOUTS_DIR="$DEPLOYMENT_DIR/layouts"

# Which dashboard's (non-secret) config to ship. secrets.conf on the device is
# never touched. A 2nd arg names the config; without one, the first line of
# the deployment's deploy-hosts whose pattern matches the host says which.
#
#   <host pattern>  <config, relative to the deployment folder>  [host-setup-elsewhere]
#
# "host-setup-elsewhere" marks a host whose nginx site and sshd are set up by
# something else: this script then leaves both alone.
HOSTS_FILE="$DEPLOYMENT_DIR/deploy-hosts"
DASH_CONFIG=""
HOST_SETUP_ELSEWHERE="no"
if [ -f "$HOSTS_FILE" ]; then
    while read -r pattern conf flag; do
        case "$pattern" in ''|'#'*) continue ;; esac
        # shellcheck disable=SC2254  # the pattern is meant to be a glob
        case "$HOST" in
            $pattern)
                DASH_CONFIG="$DEPLOYMENT_DIR/$conf"
                [ "${flag:-}" = "host-setup-elsewhere" ] && HOST_SETUP_ELSEWHERE="yes"
                break ;;
        esac
    done < "$HOSTS_FILE"
fi
if [ -n "${2:-}" ]; then
    DASH_CONFIG="$2"
    # A config named by hand: the host's own line still says how it is set up,
    # and so does a config that is listed for a host set up elsewhere.
    if [ -f "$HOSTS_FILE" ]; then
        while read -r pattern conf flag; do
            case "$pattern" in ''|'#'*) continue ;; esac
            if [ "${flag:-}" = "host-setup-elsewhere" ] && { [ "$DEPLOYMENT_DIR/$conf" = "$DASH_CONFIG" ] || [ "$conf" = "$DASH_CONFIG" ]; }; then
                HOST_SETUP_ELSEWHERE="yes"
            fi
        done < "$HOSTS_FILE"
    fi
fi
if [ -z "$DASH_CONFIG" ] || [ ! -f "$DASH_CONFIG" ]; then
    echo "[deploy] No config for host '$HOST': name one as the 2nd argument," >&2
    echo "[deploy] or add the host to $HOSTS_FILE." >&2
    exit 1
fi
echo "[deploy] Config: $DASH_CONFIG"

# ── Build the frontend ────────────────────────────────────────────────────────
FRONTEND_B64=""
HAVE_FRONTEND="no"
if [ -d "$FRONTEND_DIR" ] && command -v npm > /dev/null; then
    echo "[deploy] Building frontend..."
    # Again when the lock file is the newer one: the page is built with what it names.
    # Without --no-save npm would write that file too, and it would be the newer one for good
    INSTALLED="$FRONTEND_DIR/node_modules/.package-lock.json"
    [ "$INSTALLED" -nt "$FRONTEND_DIR/package-lock.json" ] ||
        (cd "$FRONTEND_DIR" && npm install --no-save --no-fund --no-audit && touch "$INSTALLED")
    BUILD_DIR="$FRONTEND_DIR"
    if [ -d "$DEPLOYMENT_DIR/frontend" ]; then
        # The deployment's own panes and pages, laid over this tree's in a
        # folder of their own: nothing of a deployment is written into this tree
        BUILD_DIR="$DEPLOYMENT_DIR/.build/frontend"
        "$REPO_DIR/stage-frontend.sh" "$DEPLOYMENT_DIR/frontend" "$BUILD_DIR"
    fi
    (cd "$BUILD_DIR" && npm run build)
    FRONTEND_B64="$(tar -C "$BUILD_DIR/dist" -czf - . | base64)"
    HAVE_FRONTEND="yes"
    echo "[deploy] Frontend built ($(du -sh "$BUILD_DIR/dist" | cut -f1))."
else
    echo "[deploy] WARNING: no npm (or no frontend/): the page is not built, and the host keeps the one it has." >&2
fi

# ── Pack the Python tree (providers + spool, and the deployment's packages) ───
DEPLOYMENT_PACKAGES=()
if [ -d "$DEPLOYMENT_DIR/server" ]; then
    for package in "$DEPLOYMENT_DIR/server"/*/; do
        [ -d "$package" ] || continue
        case "$(basename "$package")" in tests|scripts|__pycache__) continue ;; esac
        DEPLOYMENT_PACKAGES+=("$(basename "$package")")
    done
fi
SERVER_B64="$(tar --exclude='__pycache__' --exclude='.pytest_cache' --exclude='inactive' \
    -czf - -C "$SERVER_DIR" providers spool \
    ${DEPLOYMENT_PACKAGES[@]+-C "$DEPLOYMENT_DIR/server" "${DEPLOYMENT_PACKAGES[@]}"} | base64)"
echo "[deploy] Python tree packed${DEPLOYMENT_PACKAGES[*]+ (with ${DEPLOYMENT_PACKAGES[*]})}."

# ── The pane catalogue: this tree's panes and the deployment's own ────────────
# Stops here, before anything is sent, when a deployment's pane is refused
# (a taken name, or no word on whether it needs a model).
PANES_JSON="$(python3 "$SERVER_DIR/providers/layout/catalog.py" "$DEPLOYMENT_DIR/frontend/src/deployment")"

# ── The hand-written layouts, every one in the folder ─────────────────────────
# And the home screens' descriptions beside them (home/): the page has those built
# in, and the server reads there what each saved screen is for (asked_route.py)
LAYOUT_FILES=""
for layout in "$LAYOUTS_DIR"/*.json "$LAYOUTS_DIR"/home/*.json; do
    [ -f "$layout" ] || continue
    LAYOUT_FILES="$LAYOUT_FILES
cat > /etc/dashboard/layouts/$(printf %q "${layout#"$LAYOUTS_DIR"/}") << 'JSONEOF'
$(cat "$layout")
JSONEOF
"
done

# ── The nginx site: the deployment's ──────────────────────────────────────────
NGINX_SITE="$DEPLOYMENT_DIR/config/nginx/dashboards"
HAVE_NGINX_SITE="yes"
if [ ! -f "$NGINX_SITE" ]; then
    NGINX_SITE=/dev/null
    HAVE_NGINX_SITE="no"
    echo "[deploy] No nginx site in the deployment: the host's is left as it is."
fi

if [ -n "${DEPLOY_DRY_RUN:-}" ]; then
    echo "[deploy] Dry run: what would run on $HOST follows; nothing is sent."
    run_on_host() { cat; }
else
    echo "[deploy] Connecting to $HOST (single session)..."
    run_on_host() { ssh "$HOST" bash -s; }
fi

run_on_host << SHELL
set -e

mkdir -p "$REMOTE_PY_ROOT" /etc/dashboard/layouts/home /var/www/dashboards/app

# ── nginx site config ─────────────────────────────────────────────────────────
# First, so that a site nginx refuses stops the deploy with the host as it was.
# restart, not reload: reload fails (and aborts the deploy) if nginx is down,
# e.g. after the boot-time DNS config-test failure this file used to cause.
# A host marked host-setup-elsewhere in deploy-hosts has an nginx site and an
# sshd config that something else sets up: skip both there.
# ($HOST_SETUP_ELSEWHERE expands locally before the script is sent)
if [ "$HOST_SETUP_ELSEWHERE" != "yes" ] && [ "$HAVE_NGINX_SITE" = "yes" ] && [ -d /etc/nginx/sites-available ]; then
    rm -f /etc/dashboard/nginx-site.bak
    [ ! -f /etc/nginx/sites-available/dashboards ] || cp -p /etc/nginx/sites-available/dashboards /etc/dashboard/nginx-site.bak
    cat > /etc/nginx/sites-available/dashboards << 'NGINXEOF'
$(cat "$NGINX_SITE")
NGINXEOF
    [ -e /etc/nginx/sites-enabled/dashboards ] || ln -s /etc/nginx/sites-available/dashboards /etc/nginx/sites-enabled/dashboards
    if ! nginx -t; then
        if [ -f /etc/dashboard/nginx-site.bak ]; then
            cp -p /etc/dashboard/nginx-site.bak /etc/nginx/sites-available/dashboards
        else
            rm -f /etc/nginx/sites-enabled/dashboards /etc/nginx/sites-available/dashboards
        fi
        echo "[deploy] STOPPED: nginx refuses this site (its words are above). Nothing on the host was changed." >&2
        exit 1
    fi
    systemctl restart nginx
    echo "[deploy] nginx config updated."
fi

# ── Python tree (providers + spool, the deployment's packages), complete ──────
# Each folder is replaced whole, so a file that left this tree leaves the host
# too. The folders before stay in .before until the next deploy.
rm -rf "$REMOTE_PY_ROOT/.new" "$REMOTE_PY_ROOT/.before"
mkdir "$REMOTE_PY_ROOT/.new" "$REMOTE_PY_ROOT/.before"
base64 -d << 'PYTAREOF' | tar -xzf - -C "$REMOTE_PY_ROOT/.new"
$SERVER_B64
PYTAREOF
for folder in providers spool ${DEPLOYMENT_PACKAGES[*]+${DEPLOYMENT_PACKAGES[*]}}; do
    [ ! -e "$REMOTE_PY_ROOT/\$folder" ] || mv "$REMOTE_PY_ROOT/\$folder" "$REMOTE_PY_ROOT/.before/"
    mv "$REMOTE_PY_ROOT/.new/\$folder" "$REMOTE_PY_ROOT/"
done
rmdir "$REMOTE_PY_ROOT/.new"
echo "[deploy] Python providers + spool deployed."

# ── Static layouts + pane catalog ─────────────────────────────────────────────
$LAYOUT_FILES

cat > /etc/dashboard/panes.json << 'JSONEOF'
$PANES_JSON
JSONEOF

# ── Dashboard config (non-secret) ─────────────────────────────────────────────
# secrets.conf is never touched. Back up the current config first.
cp -f /etc/dashboard/dashboard.conf /etc/dashboard/dashboard.conf.bak 2>/dev/null || true
cat > /etc/dashboard/dashboard.conf << 'CONFEOF'
$(cat "$DASH_CONFIG")
CONFEOF
echo "[deploy] dashboard.conf updated (backup: dashboard.conf.bak)."

# ── Frontend build (React SPA) ────────────────────────────────────────────────
# ($HAVE_FRONTEND expands locally before the script is sent)
if [ "$HAVE_FRONTEND" = "yes" ]; then
    rm -rf /var/www/dashboards/app
    mkdir -p /var/www/dashboards/app
    base64 -d << 'TAREOF' | tar -xzf - -C /var/www/dashboards/app
$FRONTEND_B64
TAREOF
    echo "[deploy] Frontend deployed to /var/www/dashboards/app."
fi

# ── Main server ───────────────────────────────────────────────────────────────
cat > /usr/local/bin/dashboard_server.py << 'PYEOF'
$(cat "$SERVER_DIR/dashboard_server.py")
PYEOF

# ── MCP server (runs only where docs/DASHBOARD_MCP.md was followed) ───────────
cat > /usr/local/bin/dashboard_mcp.py << 'PYEOF'
$(cat "$SERVER_DIR/dashboard_mcp.py")
PYEOF

# ── SSH headroom (MaxStartups) ────────────────────────────────────────────────
if [ "$HOST_SETUP_ELSEWHERE" != "yes" ] && ! grep -q '^MaxStartups' /etc/ssh/sshd_config; then
    echo 'MaxStartups 50:30:200' >> /etc/ssh/sshd_config
    systemctl reload sshd
    echo "[deploy] sshd MaxStartups set."
fi

# ── The server's unit, on a host that has none ────────────────────────────────
# One that is there is left as it is: a host may have its own.
if [ "$HOST_SETUP_ELSEWHERE" != "yes" ] && ! systemctl cat dashboard-server > /dev/null 2>&1; then
    cat > /etc/systemd/system/dashboard-server.service << 'UNITEOF'
$(cat "$REPO_DIR/config/common/systemd/dashboard-server.service")
UNITEOF
    systemctl daemon-reload
    systemctl enable dashboard-server
    echo "[deploy] The host had no dashboard-server unit: installed and enabled."
fi

# ── Stop service, THEN clear activity caches, THEN start ─────────────────────
# Order matters: stop first so the old process can't re-save the cache files
# during its shutdown sequence after we've already cleared them.
systemctl stop dashboard-server || true
echo "[deploy] Service stopped."

rm -f /var/cache/dashboard/activities.json
rm -f /var/cache/dashboard/spool/activities.json
echo "[deploy] Activity cache cleared."

systemctl start dashboard-server
# "start" is content once the process exists. One that cannot run dies at once
# and is started again every five seconds, so look between two tries.
sleep 4
if ! systemctl is-active --quiet dashboard-server; then
    echo "[deploy] FAILED: the server does not stay up. Its last lines:" >&2
    journalctl -u dashboard-server -n 20 --no-pager >&2 || true
    exit 1
fi
echo "[deploy] Service started."
# Nothing where it is not installed
systemctl try-restart dashboard-mcp 2>/dev/null || true
SHELL

echo "[deploy] Done."
