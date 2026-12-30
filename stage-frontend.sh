#!/usr/bin/env bash
# Lays a deployment's page files over the composer's, in a folder of their own.
#
#   composer/stage-frontend.sh <deployment's frontend folder> <stage folder>
#
# A deployment's panes are built into the page (frontend/src/deployment/README.md).
# They are never copied into this tree: the composer's frontend/ and the
# deployment's are copied together into the stage folder, the deployment's file
# winning where both have one, and the page is built or served from there:
#
#   (cd <stage folder> && npm run build)
#
# Run it again after an edit; only files that changed are written, so a dev
# server in the stage folder reloads just those.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OVERLAY="$(cd "$1" && pwd)"
STAGE="$2"
# Again when the lock file is the newer one, as deploy.sh does
INSTALLED="$HERE/frontend/node_modules/.package-lock.json"
[ "$INSTALLED" -nt "$HERE/frontend/package-lock.json" ] ||
    (cd "$HERE/frontend" && npm install --no-save --no-fund --no-audit && touch "$INSTALLED")
mkdir -p "$STAGE"
STAGE="$(cd "$STAGE" && pwd)"
# One pass over both: with the same file in two sources the first named wins
rsync -a --delete \
    --exclude /src/deployment/home \
    --exclude node_modules --exclude dist --exclude '*.tsbuildinfo' --exclude .DS_Store \
    "$OVERLAY/" "$HERE/frontend/" "$STAGE/"
# The deployment's home screens, kept beside its layouts, go where the page
# looks for them (src/lcars/home/saved.ts)
HOMES="$OVERLAY/../layouts/home"
if [ -d "$HOMES" ]; then
    mkdir -p "$STAGE/src/deployment/home"
    rsync -a --delete --include '*.json' --exclude '*' "$HOMES/" "$STAGE/src/deployment/home/"
else
    rm -rf "$STAGE/src/deployment/home"
fi
ln -sfn "$HERE/frontend/node_modules" "$STAGE/node_modules"
