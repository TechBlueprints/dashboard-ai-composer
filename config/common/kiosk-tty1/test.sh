#!/usr/bin/env bash
# Runs on-box.sh against a fake kiosk (fake root, and stubs for systemctl, loginctl, pgrep, ...). No box needed:
#   config/common/kiosk-tty1/test.sh
# What it cannot show: that the real gdm3, getty, X and Chromium behave as the stubs do.
set -euo pipefail
C=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fails=0
t() { if eval "$2"; then echo "pass  $1"; else echo "FAIL  $1"; fails=$((fails + 1)); fi; }

# ---- stubs. World state in $W: gdm/getty/timer = active, sess.<id> = "user service tty", $R/proc/<pid>, name.<pid>
mkdir "$T/bin"
stub() { cat >"$T/bin/$1"; chmod +x "$T/bin/$1"; }
cat >"$T/bin/lib" <<'S'
proc() { mkdir -p "$R/proc/$1"; echo "$2 $3" >"$W/name.$1"; printf '%s\0' $4 >"$R/proc/$1/cmdline"; s=${5#session-}; s=${s%.scope}; [ "$s" != "$5" ] || s=2; echo "$s" >"$R/proc/$1/sessionid"
  case "$3:$5" in chromium:session-*) set -- "$1" "$2" "$3" "$4" "user@1000.service/app.slice/app-org.chromium.Chromium-$1.scope" ;; esac   # as Chromium 156 does
  echo "0::/user.slice/user-1000.slice/$5" >"$R/proc/$1/cgroup"; }
kill_name() { for f in "$W"/name.*; do [ -e "$f" ] || continue; read -r u n <"$f"; if [ "$u" = "$1" ] && [[ $n == $2 ]]; then p=${f##*.}; rm -rf "$f" "$R/proc/$p"; fi; done; }
end() { rm -f "$W/sess.$1"; for g in "$R"/proc/*/sessionid; do [ -e "$g" ] && [ "$(cat "$g")" = "$1" ] && { p=$(basename "$(dirname "$g")"); rm -rf "$R/proc/$p" "$W/name.$p"; }; done; true; }
start_x() { [ -e "$R/tmp/.X11-unix/X0" ] && echo :1 >"$W/display" || echo :0 >"$W/display"; mkdir -p "$R/tmp/.X11-unix"; touch "$R/tmp/.X11-unix/X0"; proc "$1" dashboard Xorg Xorg "session-$2.scope"; }
S
stub systemctl <<'S'
#!/usr/bin/env bash
. "$(dirname "$0")/lib"; echo "systemctl $*" >>"$W/calls"
a=(); for x in "$@"; do case "$x" in -*) ;; *) a+=("$x") ;; esac; done; set -- "${a[@]}"; now=; case " ${a[*]} " in *) ;; esac
U=$R/etc/systemd/system; H=$R/home/dashboard
stop_gdm() { rm -f "$W/gdm"; end 1; }          # leaves a stale X0 socket and the hook's user unit behind
case "$1:${2:-}" in
  stop:gdm.service) stop_gdm ;;
  start:gdm.service) [ "$(readlink "$U/gdm.service")" != /dev/null ] || { echo masked >&2; exit 1; }
    rm -f "$W/getty"; touch "$W/gdm"; echo "dashboard gdm-autologin tty2" >"$W/sess.1"; start_x 11 1
    grep -q '^chromium .*--kiosk' "$H/.config/openbox/autostart" 2>/dev/null && proc 12 dashboard chromium "chromium --kiosk" session-1.scope; true ;;
  stop:user@1000.service) rm -f "$W/userunit"; for g in "$R"/proc/*/cgroup; do [ -e "$g" ] && grep -q 'user@1000' "$g" && { p=$(basename "$(dirname "$g")"); rm -rf "$R/proc/$p" "$W/name.$p"; }; done; true ;;
  stop:getty@tty1.service) rm -f "$W/getty" ;;
  restart:getty@tty1.service) touch "$W/getty"; [ ! -e "$W/break" ] || exit 0
    grep -q 'exec startx' "$H/.bash_profile"; [ -x "$H/.xinitrc" ]
    echo "dashboard login tty1" >"$W/sess.7"; start_x 21 7
    proc 22 dashboard chromium "chromium $(tr -d '\\\n' <"$H/.xinitrc" | sed 's/.*chromium //')" session-7.scope
    proc 23 dashboard chromium "chromium --type=renderer --kiosk" session-7.scope ;;
  restart:kiosk-tty1-undo.timer) [ -e "$U/kiosk-tty1-undo.timer" ] && touch "$W/timer" ;;
  disable:kiosk-tty1-undo.timer) rm -f "$W/timer" ;;
  is-active:gdm.service) [ -e "$W/gdm" ] ;;
  is-active:getty@tty1) [ -e "$W/getty" ] ;;
  is-active:kiosk-tty1-undo.timer) [ -e "$W/timer" ] ;;
  get-default:) echo graphical.target ;;
esac
S
stub loginctl <<'S'
#!/usr/bin/env bash
. "$(dirname "$0")/lib"
case "$1" in
  list-sessions) for f in "$W"/sess.*; do [ -e "$f" ] && echo "${f##*.} x"; done; true ;;
  show-session) read -r n s t <"$W/sess.$2"; case "$4" in Name) echo "$n" ;; Service) echo "$s" ;; TTY) echo "$t" ;; esac ;;
  terminate-session) echo "terminate $2" >>"$W/calls"; end "$2" ;;
esac
S
stub pgrep <<'S'
#!/usr/bin/env bash
u='*'; o=; while [ $# -gt 0 ]; do case "$1" in -u) u=$2; shift ;; -x) n=$2; shift ;; -o) o=1 ;; esac; shift; done
r=1; for f in "$W"/name.*; do [ -e "$f" ] || continue; read -r fu fn <"$f"; [[ $fu == $u && $fn == "$n" ]] && { echo "${f##*.}"; r=0; [ -z "$o" ] || exit 0; }; done; exit $r
S
stub pkill <<'S'
#!/usr/bin/env bash
. "$(dirname "$0")/lib"; echo "pkill $*" >>"$W/calls"; [ "$1" != -KILL ] || shift; [ "$1" = -u ] || exit 9; kill_name "$2" "$4"
# systemd restarts the gdm hook's user unit (Restart=on-failure) as long as the user manager lives
[ "$4" != chromium ] || [ ! -e "$W/userunit" ] || proc 13 dashboard chromium "chromium --kiosk" user@1000.service/app.slice/kiosk-chromium.service
S
stub runuser <<'S'
#!/usr/bin/env bash
shift 3; exec env "${@:2}"
S
stub xrandr <<<$'#!/bin/sh\necho "DP-2 connected 1920x1080+0+0"; echo "   1920x1080 60.00*+"'
stub xset <<<$'#!/bin/sh\necho "  timeout:  0    cycle:  600"; echo "  DPMS is Disabled"'
stub wpctl <<<$'#!/bin/sh\nprintf " Sinks:\\n  *   $$. Built-in Audio [vol: 0.40]\\n Sources:\\n"'
stub scrot <<<$'#!/bin/sh\ntouch "$2"'
stub id <<<$'#!/bin/sh\necho 1000'
stub readlink <<<$'#!/bin/sh\ncase "$1" in /proc/*/exe) p=${1#/proc/}; cat "$W/exe.${p%/exe}" 2>/dev/null || echo /usr/lib/chromium/chromium ;; *) exec /usr/bin/readlink "$@" ;; esac'
for c in sleep flock dpkg startx openbox unclutter chromium; do stub $c <<<$'#!/bin/sh'; done

# ---- a kiosk before this script: gdm3, Chromium moved into a user unit by the gdm hook
world() {
  export R=$T/$1/root W=$T/$1/w; export KIOSK_ROOT=$R KIOSK_DIR=$T/$1/d; D=$KIOSK_DIR; B=$D/on-box.sh
  U=$R/etc/systemd/system; H=$R/home/dashboard
  mkdir -p "$W" "$D/shared" "$R/tmp" "$R/proc" "$R/usr/local/sbin" "$H/.config/openbox" "$H/.local/share/xorg" "$U/getty@tty1.service.d" "$U/apt-daily-upgrade.service.d"
  cp "$C/xinitrc" "$C/bash_profile" "$C/openbox/rc.xml" "$C/autologin/autologin.conf" "$C/systemd/disable-blanking.service" "$C/kiosk-tty1/"{kiosk-restart-if-chromium-upgraded,50-kiosk-restart.conf} "$D/shared/"
  cp "$C/kiosk-tty1/on-box.sh" "$D/"
  cp "$C/xinitrc" "$H/.xinitrc"; cp "$C/bash_profile" "$H/.bash_profile"; cp "$C/openbox/rc.xml" "$H/.config/openbox/"; cp "$C/autologin/autologin.conf" "$U/getty@tty1.service.d/"
  echo 'chromium --kiosk --password-store=basic http://localhost/rotator.html &' >"$H/.config/openbox/autostart"; chmod +x "$H/.config/openbox/autostart" "$H/.xinitrc"
  echo old >"$U/disable-blanking.service"; echo gdm-hook >"$R/usr/local/sbin/kiosk-restart-if-chromium-upgraded"
  ln -s /lib/systemd/system/gdm3.service "$U/display-manager.service"
  echo "[ 1.0] (II) Using input driver 'libinput' for 'SiS HID Touch Controller'" >"$H/.local/share/xorg/Xorg.0.log"
  touch "$W/gdm"; echo "dashboard gdm-autologin tty2" >"$W/sess.1"; . "$T/bin/lib"; start_x 11 1
  touch "$W/userunit"; proc 13 dashboard chromium "chromium --kiosk http://localhost/rotator.html" user@1000.service/app.slice/kiosk-chromium.service
  proc 90 disney chromium "chromium --kiosk https://example.invalid" system.slice/disney-browser.service   # another user's browser
  snap >"$T/$1/before"
}
snap() { (cd "$R" && find etc home usr | sort | while read -r f; do if [ -h "$f" ]; then echo "$f -> $(/usr/bin/readlink "$f")"; elif [ -f "$f" ]; then echo "$f $(ls -l "$f" | cut -c1-10) $(cksum <"$f")"; else echo "$f/"; fi; done); }
same() { diff "$T/$1/before" <(snap); }
export PATH="$T/bin:$PATH"
run() { bash "$B" "$@" >"$D/out" 2>&1; }

world a
t "switch before prepare is refused" '! run switch && same a'
t "prepare" 'run prepare http://localhost/rotator.html keep'
t "prepare touches nothing on the screen or in the files" 'same a && [ -e "$W/gdm" ]'
t "a page elsewhere is refused" '! run prepare http://example.com/ keep'
run prepare http://localhost/rotator.html keep
t "switch" 'run switch || { cat "$D/out"; false; }'
t "undo is armed after the switch" '[ -e "$W/timer" ] && grep -q "OnActiveSec=10min" "$U/kiosk-tty1-undo.timer"'
t "X got display :0" '[ "$(cat "$W/display")" = :0 ]'
t "check" 'run check || { cat "$D/out"; false; }'
t "gdm3 masked, link masked" '[ "$(readlink "$U/gdm.service")" = /dev/null ] && [ "$(readlink "$U/display-manager.service")" = /dev/null ]'
t "autostart moved aside, not deleted" '[ ! -e "$H/.config/openbox/autostart" ] && grep -q chromium "$H/.config/openbox/autostart.gdm-kiosk"'
t "the other user's browser still runs" '[ -e "$W/name.90" ]'
t "old page kept, keyring flag, pinch and pointer kept" 'grep -q "^    http://localhost/rotator.html$" "$H/.xinitrc" && grep -q -- "--password-store=basic" "$H/.xinitrc" && ! grep -qE "disable-pinch|overscroll" "$H/.xinitrc" && ! grep -q nocursor "$H/.bash_profile"'
t "prepare on a switched box is refused" '! run prepare'
proc 24 dashboard chromium "chromium --kiosk http://localhost/" session-7.scope
t "a second kiosk Chromium fails the check and confirm" '! run check && ! run confirm && [ -e "$W/timer" ]'
rm -rf "$W/name.24" "$R/proc/24"
t "confirm disarms" 'run confirm && [ ! -e "$W/timer" ] && [ ! -e "$U/kiosk-tty1-undo.timer" ] && [ ! -e "$U/kiosk-tty1-undo.service" ]'
t "page" 'run page http://localhost/ && grep -q "^    http://localhost/$" "$H/.xinitrc" && ! grep -q rotator "$H/.xinitrc" && [ "$(grep -c password-store "$H/.xinitrc")" = 1 ] && [ -x "$H/.xinitrc" ]'
K=$R/usr/local/sbin/kiosk-restart-if-chromium-upgraded
echo "/usr/lib/chromium/chromium (deleted)" >"$W/exe.90"
t "hook ignores the other user's replaced Chromium" 'bash "$K" | grep "is current" >/dev/null && [ -e "$W/sess.7" ]'
echo "/usr/lib/chromium/chromium (deleted)" >"$W/exe.22"
t "hook ends the tty1 session for the kiosk's" 'bash "$K" >/dev/null && [ ! -e "$W/sess.7" ] && [ -e "$W/name.90" ]'
systemctl restart getty@tty1.service
t "undo brings every file and link back, and gdm3 with one Chromium" 'run undo && same a && [ -e "$W/gdm" ] && [ -e "$W/name.12" ] && [ ! -e "$W/name.22" ] && [ -e "$W/name.90" ]'
t "undo twice does nothing" 'run undo && same a && grep -q "nothing to undo" "$D/out"'
t "and again: prepare, switch, check" 'run prepare http://localhost/rotator.html shared && run switch && run check'
t "shared input flags" 'grep -q -- "--disable-pinch" "$H/.xinitrc" && grep -q nocursor "$H/.bash_profile"'

world b; run prepare; touch "$W/break"
t "no Chromium on tty1: the switch undoes itself" '! run switch && same b && [ -e "$W/gdm" ] && [ -e "$W/name.12" ] && [ ! -e "$W/timer" ]'

world c; run prepare; rm "$D/shared/rc.xml"
t "an error half way: the switch undoes itself" '! run switch && same c && [ -e "$W/gdm" ] && [ -e "$W/name.12" ]'

world d; run prepare; run switch
t "the armed unit's own command undoes" '[ "$(sed -n s/^ExecStart=//p "$U/kiosk-tty1-undo.service")" = "/bin/bash $D/on-box.sh undo" ] && run undo && same d && [ -e "$W/gdm" ]'

echo; [ $fails -eq 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
