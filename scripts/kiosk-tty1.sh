#!/usr/bin/env bash
# Move a kiosk that starts its screen through gdm3 to the shared tty1 start-up, and back.
#   scripts/kiosk-tty1.sh HOST prepare [URL] [keep|shared]   checks, backup, shows the differences; screen untouched
#   scripts/kiosk-tty1.sh HOST switch                        blank screen for some seconds; undoes itself after
#                                                            UNDO_MIN (10) minutes unless confirmed
#   scripts/kiosk-tty1.sh HOST check                         all checks, and a screenshot into ./
#   scripts/kiosk-tty1.sh HOST confirm [--anyway]            keep it: the automatic undo is disarmed
#   scripts/kiosk-tty1.sh HOST undo                          back to gdm3
#   scripts/kiosk-tty1.sh HOST page URL                      another page address, kept across a session restart
#   scripts/kiosk-tty1.sh HOST status
# HOST is an ~/.ssh/config alias. URL defaults to http://localhost/. keep (default) leaves pinch,
# swipe-back and the mouse pointer as gdm3's kiosk had them; shared takes the shared files' flags, which turn them off.
set -euo pipefail
[ $# -ge 2 ] || { sed -n '2,12p' "$0"; exit 2; }
host=$1 stage=$2; shift 2
D=/root/kiosk-tty1
C=$(cd "$(dirname "$0")/.." && pwd)/config/common
S=$(mktemp -d); trap 'rm -rf "$S"' EXIT

upload() {
  mkdir "$S/shared"
  cp "$C/xinitrc" "$C/bash_profile" "$C/openbox/rc.xml" "$C/autologin/autologin.conf" "$C/systemd/disable-blanking.service" \
     "$C/kiosk-tty1/kiosk-restart-if-chromium-upgraded" "$C/kiosk-tty1/50-kiosk-restart.conf" "$S/shared/"
  cp "$C/kiosk-tty1/on-box.sh" "$S/"
  git -C "$C" describe --always --dirty >"$S/version" 2>/dev/null || true
  (cd "$S" && COPYFILE_DISABLE=1 tar --no-xattrs -cf - on-box.sh version shared) |
    ssh "$host" "umask 077; mkdir -p $D && tar -xf - --no-same-owner -C $D"
}
on_box() { ssh "$host" /bin/bash "$D/on-box.sh" "$@"; }
# As a unit on the box: a dropped connection cannot stop it half way. Not named kiosk-tty1-undo: that is the armed one.
as_unit() {
  ssh "$host" "n=\$(wc -l <$D/run.log 2>/dev/null || echo 0)
    systemd-run --quiet --collect --wait --unit=kiosk-tty1-run-$1 --setenv=UNDO_MIN=${UNDO_MIN:-10} \
      -p StandardOutput=append:$D/run.log -p StandardError=append:$D/run.log /bin/bash $D/on-box.sh $1; rc=\$?
    tail -n +\$((n + 1)) $D/run.log; exit \$rc"
}

case "$stage" in
  prepare) upload; on_box prepare "${1:-http://localhost/}" "${2:-keep}" ;;
  page) [ $# -eq 1 ] || { echo "page needs a URL" >&2; exit 2; }; upload; on_box page "$1" ;;
  switch|undo) as_unit "$stage" ;;
  check) rc=0; on_box check || rc=$?
    shot="kiosk-$host-$(date +%Y%m%d-%H%M%S).png"; scp -q "$host:$D/shot.png" "$shot" && echo "look at ./$shot"; exit $rc ;;
  confirm|status) on_box "$stage" "$@" ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
