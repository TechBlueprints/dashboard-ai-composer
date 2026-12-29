# BCM EPC-SKLU-EV Kiosk Setup Guide

This guide documents setup for a **BCM Advanced Research EPC-SKLU-EV** fanless industrial mini-PC running the Airstream dashboard. This is the *currently deployed* dashboard hardware in the Airstream — chosen over the Wyse 5070 because it is fanless, rated to a higher operating temperature, and accepts 12 V DC directly.

For the Wyse 5070 alternative (used as backup or for indoor stationary deployments), see [wyse-5070-setup.md](./wyse-5070-setup.md).

## Hardware Overview

- **Device**: BCM Advanced Research EPC-SKLU-EV (board: ECM-SKLU / EPCSKLB2A)
- **CPU**: Intel Core i3-6100U (2c/4t, 2.3 GHz, 15 W TDP)
- **GPU**: Intel HD Graphics 520 (integrated)
- **RAM**: 8 GB DDR4 (typical config; 7.7 GiB usable)
- **Storage**: 64 GB+ SSD (LVM by default)
- **Display outputs**: 2× HDMI (no DP, no native USB-C video)
- **USB**: 4× USB-A (USB 3.x), no USB-C
- **Network**: Gigabit Ethernet (`enp1s0`)
- **Power input**: 12–26 V DC (wide-range, accepts the Airstream house-battery rail directly)
- **Operating temperature**: **−10 °C to +50 °C (14 °F to 122 °F), fanless**
- **Form factor**: UL-listed industrial box PC, no moving parts

### Why this hardware

The Airstream installation requires:

- **High-temp tolerance** — sealed cabinets in a closed Airstream regularly exceed 40 °C. The BCM's 50 °C ceiling has 18 °F of headroom over the Wyse's 40 °C limit.
- **Fanless reliability** — no fan = no clog point in a dusty/vibrating environment, no acoustic noise.
- **Native 12 V DC** — wires straight to the house-battery rail, no inverter loss, no AC adapter to fail.

The trade-off is fewer display outputs (2× HDMI vs. the Wyse Extended's 6 outputs incl. AMD discrete GPU and USB-C DP-Alt). For a single-display Airstream cabinet this is a non-issue.

## Prerequisites

- Fresh Debian Trixie (or Bookworm) installation
- Root SSH access to the device
- Network connectivity (the router's LAN)
- HDMI display connected (the running deployment uses a USB-C portable touchscreen via an HDMI + USB-A → USB-C combiner cable, see "Touchscreen" below)

## Step 1: Base System Packages

```bash
ssh root@DEVICE_IP "apt update && apt install -y \
    chromium \
    openbox \
    xorg \
    xinit \
    unclutter \
    xdotool \
    xinput \
    evtest \
    scrot \
    nginx \
    python3 \
    python3-urllib3 \
    python3-websocket \
    jq \
    curl \
    firmware-intel-graphics \
    firmware-intel-misc \
    firmware-realtek"
```

Differences vs. the Wyse 5070 package list:

| Package | Purpose |
|---|---|
| `firmware-intel-graphics`, `firmware-intel-misc` | HD 520 driver firmware (Skylake) |
| `xinput` | Touchscreen device inspection / calibration |
| `evtest` | Verify raw input events from the touchscreen |
| (omitted) `firmware-amd-graphics` | No discrete AMD GPU on this board |
| `firmware-realtek` | Same package as the Wyse, different reason: firmware for the Realtek RTL8761BU USB Bluetooth dongle (`0bda:a729`). Without it `hci0` stays DOWN with a zeroed address |

`task-desktop` / `task-gnome-desktop` / `task-lxqt-desktop` are intentionally **not** installed — they are bloat for a kiosk. Install only the X server and a single window manager.

## Step 2: Create the `dashboard` User

```bash
ssh root@DEVICE_IP "
    id dashboard 2>/dev/null || useradd -m -s /bin/bash dashboard
    usermod -aG audio,video,plugdev,netdev dashboard
    
    mkdir -p /var/www/dashboards \
             /var/cache/dashboard \
             /etc/dashboard \
             /home/dashboard/.config/openbox \
             /etc/systemd/system/getty@tty1.service.d \
             /opt/dashboard/scripts
    
    chown -R dashboard:dashboard /var/cache/dashboard /home/dashboard
"
```

If the host shipped with a default UID 1000 user under a different name, rename it rather than creating a new one to avoid UID-1000 ownership churn:

```bash
usermod -l dashboard <oldname>
groupmod -n dashboard <oldname>
usermod -d /home/dashboard dashboard    # if home dir was already at /home/dashboard
```

## Step 3: Auto-Login on tty1

```bash
ssh root@DEVICE_IP "cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf << 'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin dashboard --noclear %I \$TERM
EOF"
```

## Step 4: `~/.bash_profile` — Start X on Login

```bash
ssh root@DEVICE_IP "cat > /home/dashboard/.bash_profile << 'EOF'
# Auto-start X on login on tty1
if [[ -z \$DISPLAY ]] && [[ \$(tty) = /dev/tty1 ]]; then
    exec startx -- -nocursor
fi
EOF
chown dashboard:dashboard /home/dashboard/.bash_profile"
```

## Step 5: HDMI Mirror Script

The BCM has 2 HDMI outputs and the deployment expects them to mirror automatically when both are plugged in. Drop in a mirror script driven by `xrandr`:

```bash
ssh root@DEVICE_IP "cat > /usr/local/bin/mirror-displays.sh << 'EOF'
#!/bin/bash
# Mirror all connected outputs to the primary one at primary's native mode.
# Idempotent — safe to call repeatedly. Logs to stderr.
set -u
display_arg=\"\${DISPLAY:-:0}\"
auth_arg=\"\${XAUTHORITY:-\$(ls /tmp/serverauth.* 2>/dev/null | head -1)}\"
export DISPLAY=\"\$display_arg\" XAUTHORITY=\"\$auth_arg\"

mapfile -t connected < <(xrandr --query | awk '/ connected/ {print \$1}')
[ \"\${#connected[@]}\" -eq 0 ] && { echo 'mirror-displays: no connected outputs' >&2; exit 0; }

primary=\"\${connected[0]}\"
primary_mode=\$(xrandr --query | awk -v o=\"\$primary\" '
    \$1==o {found=1; next}
    found && /^[A-Z]/ {exit}
    found && NF>=2 {print \$1; exit}')
[ -z \"\$primary_mode\" ] && primary_mode=1920x1080

xrandr --output \"\$primary\" --mode \"\$primary_mode\" --pos 0x0 --primary
for out in \"\${connected[@]:1}\"; do
    xrandr --output \"\$out\" --mode \"\$primary_mode\" --same-as \"\$primary\" 2>/dev/null \\
        || xrandr --output \"\$out\" --auto --same-as \"\$primary\"
done
EOF
chmod +x /usr/local/bin/mirror-displays.sh"
```

## Step 6: `~/.xinitrc` — Window Manager + Mirror + Hotplug Watcher + Chromium

```bash
ssh root@DEVICE_IP "cat > /home/dashboard/.xinitrc << 'EOF'
#!/bin/bash

# Disable all screen blanking / DPMS
xset s off
xset s noblank
xset -dpms
xset s 0 0

# Hide cursor when idle
unclutter -idle 0.5 -root &

# Window manager
openbox &
sleep 2

# Mirror all connected HDMI outputs at startup
/usr/local/bin/mirror-displays.sh

# Watch DRM hotplug and re-mirror when an HDMI cable is plugged/unplugged.
(
    prev=\"\"
    while true; do
        cur=\$(cat /sys/class/drm/card0-HDMI-A-*/status 2>/dev/null | tr -d '\\n')
        if [ \"\$cur\" != \"\$prev\" ]; then
            sleep 1
            /usr/local/bin/mirror-displays.sh
            prev=\"\$cur\"
        fi
        sleep 3
    done
) &

# Belt-and-suspenders: keep blanking off
while true; do
    xset s off s noblank -dpms
    sleep 300
done &

# Chromium kiosk
chromium \\
    --kiosk \\
    --no-first-run \\
    --disable-infobars \\
    --disable-session-crashed-bubble \\
    --disable-features=TranslateUI \\
    --noerrdialogs \\
    --disable-pinch \\
    --overscroll-history-navigation=0 \\
    --check-for-update-interval=31536000 \\
    --disable-component-update \\
    --disable-background-networking \\
    --disable-sync \\
    --disable-default-apps \\
    --disable-extensions \\
    --disable-hang-monitor \\
    --disable-popup-blocking \\
    --disable-prompt-on-repost \\
    --disable-restore-session-state \\
    --start-fullscreen \\
    --start-maximized \\
    --touch-events=enabled \\
    http://localhost/
EOF
chmod +x /home/dashboard/.xinitrc
chown dashboard:dashboard /home/dashboard/.xinitrc"
```

`--touch-events=enabled` forces Chromium's `TouchEvent` API on so the page's swipe handlers fire. Without it Chromium tries to auto-detect, which is sometimes fragile when libinput translates touches to pointer events.

## Step 7: Openbox Window Manager

Same as the Wyse setup — see [wyse-5070-setup.md, Step 6](./wyse-5070-setup.md#step-6-configure-openbox-window-manager).

## Step 8: Nginx Configuration (Boot-Resilient)

The nginx config must contain **no external hostnames** — nginx resolves `proxy_pass`
hostnames during its boot-time config test, which runs before DHCP/DNS is ready on a
cold start and takes nginx down permanently (this bit us 2026-08: a leftover Gemini
proxy block killed nginx on reboot). All upstreams are IP literals and all `listen`
directives are wildcard port binds, so nginx starts with no lease at all. If a
hostname upstream is ever needed again, defer resolution to request time with a
`resolver` directive plus a `set $upstream_var hostname;` / `proxy_pass https://$upstream_var/;`
pattern instead of a literal hostname.

As belt-and-suspenders, order nginx after the network and retry on a failed start:

```bash
ssh root@DEVICE_IP "
mkdir -p /etc/systemd/system/nginx.service.d
cat > /etc/systemd/system/nginx.service.d/wait-for-network.conf << 'EOF'
[Unit]
After=network-online.target
Wants=network-online.target

[Service]
# If startup fails (e.g. a config that needs DNS before the router is up),
# keep retrying instead of giving up after one attempt.
Restart=on-failure
RestartSec=10
EOF
systemctl daemon-reload

# Enable a wait-online unit so the target actually blocks until DHCP finishes
systemctl enable ifupdown-wait-online.service
"
```

The rest of the nginx config (location blocks, sites-enabled symlink) is identical to the Wyse setup.

## Step 9: Dashboard Server systemd Unit

Same as the Wyse setup. See [wyse-5070-setup.md, Step 8](./wyse-5070-setup.md#step-8-create-dashboard-server-service).

## Step 10: Touchscreen

The deployed unit drives a USB-C portable touchscreen via an **HDMI + USB-A → USB-C combiner cable** (e.g. fairikabe / Loryi style). The combiner muxes HDMI's TMDS lanes onto USB-C high-speed pins for video, while the USB-A plug carries USB 2.0 data over the USB-C D+/D− pins for the touch HID.

### Verify the touchscreen enumerates

```bash
ssh root@DEVICE_IP "
    lsusb | grep -i 'CH57x\\|touch\\|wch'
    cat /proc/bus/input/devices | grep -A4 -i 'CH57x\\|touch'
    su - dashboard -c 'DISPLAY=:0 xinput list' | grep -i 'CH57x\\|touch'
"
```

The deployed unit shows up as `wch.cn CH57x` (vendor `1a86:e5e3`, the WCH HID-multitouch controller) on `/dev/input/event1`. Kernel binds it to `hid-multitouch`; X picks it up via libinput as a slave pointer with PROP=2 (direct touch).

### Test raw events

```bash
ssh root@DEVICE_IP "timeout 5 evtest --grab /dev/input/event1"
```

Touch the screen during the 5-second window — you should see `BTN_TOUCH`, `ABS_X`, `ABS_Y`, `ABS_MT_SLOT`, `ABS_MT_TRACKING_ID` events streaming.

### Calibration

The default identity matrix usually works. If touches land in wrong spots after a hardware change:

```bash
# Map the touch device to a specific output (useful when only one HDMI is the touchscreen)
ssh root@DEVICE_IP "su - dashboard -c 'DISPLAY=:0 xinput map-to-output \"wch.cn CH57x\" HDMI-2'"
```

For finer adjustment, set the `Coordinate Transformation Matrix` property via `xinput set-prop`.

### Swipe gestures

The page takes a horizontal swipe anywhere (60 px or more, within 600 ms) as "next state" or "previous state" of the layout (`frontend/src/layout/LayoutEngine.tsx`). A swipe inside a slot whose panes take turns moves that slot only.

## Step 11: Disable Sleep / Hibernate

Same as the Wyse setup:

```bash
ssh root@DEVICE_IP "
    systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
    echo 0 > /sys/module/kernel/parameters/consoleblank 2>/dev/null || true
"
```

## Step 12: Power & Mounting Notes

- **Power**: Wire the BCM's 12–26 V DC input directly to the Airstream's switched 12 V house rail. No inverter needed.
- **Cabinet airflow**: The BCM is fanless and dissipates through the chassis. Allow ~20 mm of clearance on the heatsink side; do not enclose it in foam or insulation. A small passive vent in the cabinet door is good practice for hot-day soak.
- **Mounting orientation**: Any. The chassis is rated for vibration without rotational hardware (no fans, SSD only).

## Hardware Notes

### What the BCM does *not* have

- **No USB-C output** — DDI A is internally routed to an unused eDP port; the externally exposed USB-A ports cannot do DP-Alt. To drive a USB-C monitor, use the HDMI + USB-A combiner cable described in Step 10.
- **No discrete GPU slot** — Skylake iGPU only. Two HDMI outputs, no DisplayPort.
- **No native Wi-Fi on this SKU** — Ethernet only. The Airstream uses a Peplink router for connectivity.

### BIOS Settings

Access BIOS with `Del` during boot:

- Disable Secure Boot (for Linux)
- Set boot order to internal SSD first
- Confirm DC input voltage range matches your house-battery rail (12 V default)

## Verification

```bash
ssh root@DEVICE_IP "
    echo 'nginx:' \$(systemctl is-active nginx)
    echo 'dashboard-server:' \$(systemctl is-active dashboard-server)
    echo 'getty@tty1:' \$(systemctl is-active getty@tty1)
    pgrep -a chromium | head -1
    su - dashboard -c 'DISPLAY=:0 xrandr | grep -E \"connected|\\*\"'
    su - dashboard -c 'DISPLAY=:0 xinput list' | grep -i CH57x
    curl -sI http://localhost/ | head -1
    curl -s http://localhost/api/status | jq '\.\['gps','peplink_updated'\]
"
```

Expected: all three services active, Chromium running, both HDMI outputs at `1920x1080+0+0` (mirrored), `wch.cn CH57x` listed under xinput, `HTTP 200`, GPS / peplink_updated populated.
