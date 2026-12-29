#!/bin/bash
# Move a kiosk from gdm3 to the shared tty1 start-up (getty autologin -> startx -> Openbox -> Chromium), and back.
# Runs ON the kiosk as root, from /root/kiosk-tty1, where scripts/kiosk-tty1.sh puts it with the shared files.
# Everything it needs, the undo included, is then on the box: neither the network nor this repo is needed.
# Stages: prepare, switch, check, confirm, undo, page URL, status.
set -euo pipefail

R="${KIOSK_ROOT:-}"                          # a fake root, for the tests only
D="${KIOSK_DIR:-/root/kiosk-tty1}"
U=dashboard
PROC=$R/proc
H=$R/home/$U
UNIT=$R/etc/systemd/system
UNDO_MIN="${UNDO_MIN:-10}"
DM_LINK=$UNIT/display-manager.service
GDM_MASK=$UNIT/gdm.service
AUTOSTART=$H/.config/openbox/autostart
ASIDE=$AUTOSTART.gdm-kiosk                   # Openbox runs only the exact name "autostart"
MANAGED=(
  "$UNIT/getty@tty1.service.d/autologin.conf"
  "$H/.bash_profile"
  "$H/.xinitrc"
  "$H/.config/openbox/rc.xml"
  "$AUTOSTART"
  "$UNIT/disable-blanking.service"
  "$DM_LINK"
  "$GDM_MASK"
  "$R/usr/local/sbin/kiosk-restart-if-chromium-upgraded"
  "$UNIT/apt-daily-upgrade.service.d/50-kiosk-restart.conf"
)

say() { echo "$(date '+%F %T') $*"; }
die() { say "STOP: $*" >&2; exit 1; }
there() { [ -e "$1" ] || [ -h "$1" ]; }
# Whether the input holds the text. Not "grep -q": it stops at the first match, the writer is then cut short,
# and with pipefail the find counts as a failure.
has() { grep -- "$1" >/dev/null; }
as_kiosk() { runuser -u $U -- env DISPLAY=:0 XAUTHORITY="$(xauth_file)" XDG_RUNTIME_DIR="/run/user/$(id -u $U)" "$@"; }
xauth_file() {
  if systemctl -q is-active gdm.service; then echo "/run/user/$(id -u $U)/gdm/Xauthority"; else echo "/home/$U/.Xauthority"; fi
}

# The kiosk's logind session: "ID SERVICE TTY", for tty1 or for gdm's autologin.
session() {
  local s name svc tty
  for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do
    name=$(loginctl show-session "$s" -p Name --value 2>/dev/null) || continue
    [ "$name" = $U ] || continue
    svc=$(loginctl show-session "$s" -p Service --value); tty=$(loginctl show-session "$s" -p TTY --value)
    case "$1:$svc:$tty" in tty1:*:tty1|gdm:gdm-autologin:*) echo "$s $svc $tty"; return 0 ;; esac
  done
  return 1
}
# The kiosk's browser processes (not their children): the ones with --kiosk and without --type=.
browsers() {
  local p
  for p in $(pgrep -u $U -x chromium || true); do
    tr '\0' ' ' <"$PROC/$p/cmdline" 2>/dev/null | has '--type=' && continue
    tr '\0' ' ' <"$PROC/$p/cmdline" 2>/dev/null | has '--kiosk' && echo "$p"
  done
  return 0
}
# By the audit session id, which follows a process everywhere. Not by cgroup: Chromium 156 moves itself out of the
# session's scope into one of the user manager's (app-org.chromium.Chromium-<pid>.scope).
in_session() { [ "$(cat "$PROC/$1/sessionid" 2>/dev/null)" = "$2" ]; }
wait_for() { local n=$1; shift; while ! "$@"; do n=$((n - 1)); [ $n -gt 0 ] || return 1; sleep 1; done; }
kiosk_up() { local s; s=$(session "$1") && [ -n "$(browsers)" ] && in_session "$(browsers | head -n 1)" "${s%% *}"; }
no_x() { ! pgrep -u $U -x Xorg >/dev/null; }

# After a session ended: nothing of it may be left to fight the next one for display :0 or Chromium's profile.
clear_display() {
  systemctl stop "user@$(id -u $U).service" 2>/dev/null || true   # also ends a kiosk-chromium.service left by the gdm hook
  wait_for 15 no_x || { pkill -u $U -x Xorg || true; wait_for 5 no_x || pkill -KILL -u $U -x Xorg || true; }
  pkill -u $U -x chromium || true
  # startx takes the next free display number when :0 looks taken; everything here expects :0
  if no_x && ! pgrep -x Xorg >/dev/null; then rm -f "$R/tmp/.X0-lock" "$R/tmp/.X11-unix/X0"; fi
}

look_now() {   # what must be the same before and after
  as_kiosk xrandr --query | grep -E ' connected|\*'
  grep -oE "Using input driver .*" "$H/.local/share/xorg/Xorg.0.log" | sort -u
  as_kiosk wpctl status 2>/dev/null | sed -n '/Sinks:/,/Sources:/p' | grep '\*' | sed 's/^[^*]*\* *[0-9]*\. *//' || true
}

make_files() {   # make_files URL: this box's versions of the shared files, in $D/new
  local url=$1 x=$D/new/xinitrc b=$D/new/bash_profile
  [[ $url =~ ^http://localhost(/[A-Za-z0-9._/-]*)?$ ]] || die "page address must be on http://localhost: $url"
  mkdir -p "$D/new"
  # The page address, and --password-store=basic: with GNOME's keyring installed and none created yet, Chromium
  # could otherwise ask for a keyring password on the screen. gdm's autostart had the flag too.
  awk -v url="$url" -v have="$(grep -c 'password-store=basic' "$D/shared/xinitrc")" '
    /^ *http:\/\/localhost[^ ]*$/ { match($0, /^ */); p = substr($0, 1, RLENGTH)
      if (!have) print p "--password-store=basic \\"; print p url; next }
    { print }' "$D/shared/xinitrc" >"$x"
  cp "$D/shared/bash_profile" "$b"
  if [ "$(cat "$D/input")" = keep ]; then
    # Pinch, swipe-back and the pointer work on this box's touch screen today; the shared files turn them off.
    sed -i.tmp -e '/^ *--disable-pinch \\$/d' -e '/^ *--overscroll-history-navigation=0 \\$/d' "$x"
    sed -i.tmp -e 's/^\( *exec startx\) -- -nocursor$/\1/' "$b"
    rm -f "$x.tmp" "$b.tmp"
    ! grep -qE 'disable-pinch|overscroll-history' "$x" && ! grep -q nocursor "$b" || die "shared files changed: input flags not found where expected"
  fi
  bash -n "$x" && bash -n "$b" || die "generated files do not parse"
  [ "$(grep -c "^ *$url\$" "$x")" = 1 ] && [ "$(grep -c 'password-store=basic' "$x")" = 1 ] || die "shared xinitrc changed: page address line not found"
  echo "$url" >"$D/new/url"
}

put() {   # put MODE OWNER SRC DST
  mkdir -p "$(dirname "$4")"
  rm -f "$4.kiosk-new"; cp "$3" "$4.kiosk-new"; chmod "$1" "$4.kiosk-new"
  if [ -z "$R" ]; then chown "$2" "$4.kiosk-new"; fi
  mv -f "$4.kiosk-new" "$4"
}

packages_idle() {
  [ -z "$(dpkg --audit 2>&1)" ] || die "dpkg has unfinished packages: finish the upgrade first"
  if pgrep -x dpkg >/dev/null || pgrep -x apt-get >/dev/null; then die "a package run is going on"; fi
}

prepare() {   # prepare [URL] [keep|shared]: checks, backup, files. The screen is not touched.
  local f rel
  case "$(cat "$D/state" 2>/dev/null)" in switching|tty1) die "already switched: use 'page URL', or undo first" ;; esac
  echo "${2:-keep}" >"$D/input"; case "$(cat "$D/input")" in keep|shared) ;; *) die "input must be keep or shared" ;; esac
  for f in startx openbox unclutter chromium xset scrot; do command -v $f >/dev/null || die "$f is not installed"; done
  packages_idle
  make_files "${1:-http://localhost/}"
  # gdm3 still has the screen in every state that gets here, so what is live now is what undo must bring back.
  if [ -e "$D/backup" ]; then mv "$D/backup" "$D/backup.until-$(date +%Y%m%d-%H%M%S)"; fi
  mkdir -p "$D/backup"
  for f in "${MANAGED[@]}"; do
    rel=${f#"$R"}
    if there "$f"; then mkdir -p "$D/backup$(dirname "$rel")"; cp -pPR "$f" "$D/backup$rel"; else echo "$rel" >>"$D/backup/.absent"; fi
  done
  touch "$D/backup/.complete"
  look_now >"$D/look.before" || true
  say "backup in $D/backup; not there before: $(tr '\n' ' ' <"$D/backup/.absent" 2>/dev/null)"
  echo "--- same before and after:"; cat "$D/look.before"
  echo "--- .xinitrc, now -> after:"; diff -u "$H/.xinitrc" "$D/new/xinitrc" || true
  echo "--- .bash_profile, now -> after:"; diff -u "$H/.bash_profile" "$D/new/bash_profile" || true
  echo "--- disable-blanking.service, now -> after:"; diff -u "$UNIT/disable-blanking.service" "$D/shared/disable-blanking.service" || true
  echo prepared >"$D/state"; say "prepared; the screen was not touched"
}

arm() {   # a real unit, not systemd-run: it survives a power cut and then counts from the boot
  cat >"$UNIT/kiosk-tty1-undo.service" <<EOT
[Unit]
Description=Put the gdm3 kiosk back: the tty1 one was not confirmed
[Service]
Type=oneshot
ExecStart=/bin/bash $D/on-box.sh undo
EOT
  cat >"$UNIT/kiosk-tty1-undo.timer" <<EOT
[Unit]
Description=Automatic undo of the tty1 kiosk, unless confirmed
[Timer]
OnActiveSec=${UNDO_MIN}min
AccuracySec=1s
[Install]
WantedBy=timers.target
EOT
  systemctl daemon-reload; systemctl enable kiosk-tty1-undo.timer; systemctl restart kiosk-tty1-undo.timer
  systemctl -q is-active kiosk-tty1-undo.timer || die "the automatic undo did not arm: nothing changed"
  say "automatic undo armed: $UNDO_MIN minutes from now"
}
disarm() {
  systemctl disable --now kiosk-tty1-undo.timer 2>/dev/null || true
  rm -f "$UNIT/kiosk-tty1-undo.timer" "$UNIT/kiosk-tty1-undo.service"; systemctl daemon-reload
}

switch() {
  [ "$(cat "$D/state" 2>/dev/null)" = prepared ] && [ -e "$D/backup/.complete" ] || die "run prepare first"
  exec 9>"$D/lock"; flock -n 9 || die "another stage is running"
  packages_idle
  arm
  echo switching >"$D/state"
  trap 'say "the switch failed: undoing now"; undo_locked; exit 1' EXIT   # any error from here on
  # Files first: none of them affects the session that is on the screen.
  put 0644 root:root "$D/shared/autologin.conf" "$UNIT/getty@tty1.service.d/autologin.conf"
  put 0644 $U:$U "$D/new/bash_profile" "$H/.bash_profile"
  put 0755 $U:$U "$D/new/xinitrc" "$H/.xinitrc"
  put 0644 $U:$U "$D/shared/rc.xml" "$H/.config/openbox/rc.xml"
  put 0644 root:root "$D/shared/disable-blanking.service" "$UNIT/disable-blanking.service"
  put 0755 root:root "$D/shared/kiosk-restart-if-chromium-upgraded" "$R/usr/local/sbin/kiosk-restart-if-chromium-upgraded"
  put 0644 root:root "$D/shared/50-kiosk-restart.conf" "$UNIT/apt-daily-upgrade.service.d/50-kiosk-restart.conf"
  if [ -e "$AUTOSTART" ]; then mv -f "$AUTOSTART" "$ASIDE"; fi
  systemctl daemon-reload; systemctl enable getty@tty1.service disable-blanking.service

  say "SCREEN GOES BLANK"
  systemctl stop gdm.service
  # Masked, not only unlinked: gdm3's postinst puts a missing display-manager link back on every gdm3 update,
  # and gdm3 would then take the screen at the next boot. It leaves a masked one alone.
  ln -sfn /dev/null "$DM_LINK"; ln -sfn /dev/null "$GDM_MASK"; systemctl daemon-reload
  clear_display
  systemctl reset-failed getty@tty1.service 2>/dev/null || true
  systemctl restart getty@tty1.service
  if ! wait_for 60 kiosk_up tty1; then
    say "no Chromium in a tty1 session after 60 s"; exit 1
  fi
  say "CHROMIUM RUNS on tty1 (the page can take up to 30 s more to appear)"
  systemctl restart disable-blanking.service || say "disable-blanking.service failed (X blanking is off through .xinitrc anyway)"
  echo tty1 >"$D/state"; trap - EXIT
  say "switched; NOT confirmed: gdm3 comes back by itself unless you run confirm"
}

check() {   # exit 0 only if all hold; the picture itself is for a person to look at
  local bad=0 s sid b
  ok() { if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; bad=1; fi; }
  s=$(session tty1) || s="none none none"
  # shellcheck disable=SC2034  # used inside eval
  sid=${s%% *}
  b=$(browsers)
  ok "dashboard session on tty1 ($s)" '[ "$sid" != none ]'
  ok "exactly one kiosk Chromium (${b//$'\n'/ })" '[ "$(wc -w <<<"$b")" -eq 1 ]'
  ok "it belongs to the tty1 session" '[ -n "$b" ] && [ "$sid" != none ] && in_session "$(head -n 1 <<<"$b")" "$sid"'
  ok "gdm3 stopped" '! systemctl -q is-active gdm.service'
  ok "gdm3 and the display manager link masked" '[ "$(readlink "$DM_LINK")" = /dev/null ] && [ "$(readlink "$GDM_MASK")" = /dev/null ]'
  ok "no second launcher in Openbox autostart" '[ ! -e "$AUTOSTART" ]'
  ok "getty@tty1 active and enabled, default target graphical" 'systemctl -q is-active getty@tty1 && systemctl -q is-enabled getty@tty1 && [ "$(systemctl get-default)" = graphical.target ]'
  ok "X blanking and DPMS off" 'as_kiosk xset q | has "DPMS is Disabled" && as_kiosk xset q | has "timeout:  0"'
  systemctl -q is-active disable-blanking && echo "ok    disable-blanking.service" || echo "note  disable-blanking.service is not active (.xinitrc keeps X awake anyway)"
  look_now >"$D/look.after" || true
  ok "resolution, rotation, inputs and sound output as before" 'diff "$D/look.before" "$D/look.after"'
  ok "Chromium upgrade hook answers" '"$R/usr/local/sbin/kiosk-restart-if-chromium-upgraded"'
  ok "sshd and NetworkManager active" 'systemctl -q is-active ssh && systemctl -q is-active NetworkManager'
  grep -H . /sys/class/drm/card*-*/enabled | grep ':enabled' || true
  rm -f "$R/tmp/kiosk-shot.png"; as_kiosk scrot -o "$R/tmp/kiosk-shot.png" && mv -f "$R/tmp/kiosk-shot.png" "$D/shot.png" && echo "screenshot $D/shot.png"
  systemctl list-timers kiosk-tty1-undo.timer --no-legend --no-pager || true
  return $bad
}

confirm() {   # confirm [--anyway]: only after somebody saw the dashboard on the real screen
  check || [ "${1:-}" = --anyway ] || die "checks failed: the automatic undo stays armed"
  disarm; say "confirmed: automatic undo disarmed"
}

undo_locked() {
  [ -e "$D/backup/.complete" ] || die "no backup in $D/backup"
  local f rel s
  trap - EXIT; set +e    # whatever fails on the way, gdm3 must be started at the end
  say "SCREEN GOES BLANK (undo)"
  systemctl stop getty@tty1.service || true       # first, or it logs in again
  if s=$(session tty1); then loginctl terminate-session "${s%% *}" || true; fi
  clear_display
  rm -f "$DM_LINK" "$GDM_MASK" "$ASIDE"
  for f in "${MANAGED[@]}"; do
    rel=${f#"$R"}
    if there "$D/backup$rel"; then rm -f "$f"; cp -pPR "$D/backup$rel" "$f"; else rm -f "$f"; fi
  done
  systemctl daemon-reload
  systemctl start gdm.service
  echo undone >"$D/state"
  if wait_for 60 kiosk_up gdm; then say "undone: Chromium runs in the gdm3 session"; else say "gdm3 is back but no kiosk Chromium in its session after 60 s: look at the screen"; fi
  disarm
}
undo() { exec 9>"$D/lock"; flock -w 120 9 || die "another stage is running"
  case "$(cat "$D/state" 2>/dev/null)" in switching|tty1) undo_locked ;; *) disarm; say "nothing to undo" ;; esac; }

page() {   # page URL: another address for the kiosk; takes effect when the session restarts
  [ "$(cat "$D/state" 2>/dev/null)" = tty1 ] || die "not switched to tty1"
  make_files "$1"; cp -p "$H/.xinitrc" "$D/xinitrc.before-page"
  put 0755 $U:$U "$D/new/xinitrc" "$H/.xinitrc"
  say "page is now $1; show it with: systemctl restart getty@tty1"
}

status() {
  echo "state: $(cat "$D/state" 2>/dev/null || echo none); page: $(cat "$D/new/url" 2>/dev/null); input: $(cat "$D/input" 2>/dev/null)"
  systemctl list-timers kiosk-tty1-undo.timer --no-legend --no-pager; tail -n 20 "$D/run.log" 2>/dev/null || true
}

# The tests source this file for its functions.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  c="${1:-}"; [ $# -eq 0 ] || shift
  case "$c" in prepare|switch|check|confirm|undo|page|status) "$c" "$@" ;; *) sed -n '2,6p' "$0"; exit 2 ;; esac
fi
