# Dell Wyse 5070 Kiosk Setup Guide

This guide documents the complete setup process for configuring a Dell Wyse 5070 (or similar device) as a kiosk display running Debian.

## Hardware Overview

- **Device**: Dell Wyse 5070 Extended
- **RAM**: 16GB recommended (8GB minimum)
- **Storage**: 64GB+ eMMC or SSD
- **GPU Options**:
  - Integrated Intel UHD 600 (sufficient for 1080p)
  - AMD Radeon RX 550 (optional, for 4K or multi-display)
- **Display Ports**: DisplayPort, VGA (varies by model)
- **Network**: Gigabit Ethernet, optional WiFi

## Prerequisites

- Fresh Debian Trixie (or Bookworm) installation
- Root SSH access to the device
- Network connectivity
- Display connected via HDMI, DisplayPort, or adapter

> **Installed with a Debian desktop (gdm3 owns the screen)?** The steps below are then not enough: gdm3 stops
> `getty@tty1`. Use `scripts/kiosk-tty1.sh`, which says what each of its steps does.

## Step 1: Base System Packages

```bash
ssh root@DEVICE_IP "apt update && apt install -y \
    chromium \
    openbox \
    xorg \
    xinit \
    unclutter \
    xdotool \
    scrot \
    nginx \
    python3 \
    python3-urllib3 \
    python3-websocket \
    jq \
    curl \
    wakeonlan \
    firmware-realtek"
```

### Package Purposes

| Package | Purpose |
|---------|---------|
| `chromium` | Web browser for kiosk display |
| `openbox` | Lightweight window manager |
| `xorg`, `xinit` | X Window System |
| `unclutter` | Hides mouse cursor when idle |
| `xdotool` | Simulates keyboard/mouse input (for remote refresh) |
| `scrot` | Screenshot capture for remote debugging |
| `nginx` | Web server and reverse proxy |
| `python3`, `python3-urllib3` | Dashboard server runtime |
| `python3-websocket` | Samsung TV control (if needed) |
| `jq` | JSON processing for debugging |
| `curl` | HTTP client for testing |
| `wakeonlan` | Wake-on-LAN for TV control (if needed) |
| `firmware-realtek` | Realtek WiFi/Ethernet firmware |

## Step 2: Create Dashboard User

```bash
ssh root@DEVICE_IP "
    # Create dashboard user if not exists
    id dashboard 2>/dev/null || useradd -m -s /bin/bash dashboard
    
    # Create required directories
    mkdir -p /var/www/dashboards          # HTML files served by nginx
    mkdir -p /var/cache/dashboard          # Runtime state and cache
    mkdir -p /etc/dashboard                # Configuration files
    mkdir -p /home/dashboard/.config/openbox  # Window manager config
    mkdir -p /etc/systemd/system/getty@tty1.service.d  # Autologin config
    mkdir -p /opt/dashboard/scripts        # Control scripts
    
    # Set ownership
    chown -R dashboard:dashboard /var/cache/dashboard
    chown -R dashboard:dashboard /home/dashboard
"
```

## Step 3: Configure Auto-Login

Create the getty autologin override:

```bash
ssh root@DEVICE_IP "cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf << 'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin dashboard --noclear %I \$TERM
EOF"
```

## Step 4: Configure Bash Profile to Start X

```bash
ssh root@DEVICE_IP "cat > /home/dashboard/.bash_profile << 'EOF'
# Start X on login to tty1
if [ -z \"\$DISPLAY\" ] && [ \"\$(tty)\" = \"/dev/tty1\" ]; then
    exec startx
fi
EOF
chown dashboard:dashboard /home/dashboard/.bash_profile"
```

## Step 5: Configure X Startup (xinitrc)

```bash
ssh root@DEVICE_IP "cat > /home/dashboard/.xinitrc << 'EOF'
#!/bin/bash

# Disable screen blanking and DPMS
xset s off
xset s noblank
xset -dpms

# Hide cursor after 1 second of inactivity
unclutter -idle 1 -root &

# Start window manager
openbox &

# Wait for window manager to start
sleep 2

# Start Chromium in kiosk mode
chromium --kiosk --noerrdialogs --disable-infobars --no-first-run \
    --disable-session-crashed-bubble --disable-features=TranslateUI \
    --check-for-update-interval=31536000 \
    http://localhost/
EOF
chmod +x /home/dashboard/.xinitrc
chown dashboard:dashboard /home/dashboard/.xinitrc"
```

## Step 6: Configure Openbox Window Manager

```bash
ssh root@DEVICE_IP "cat > /home/dashboard/.config/openbox/rc.xml << 'EOF'
<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<openbox_config xmlns=\"http://openbox.org/3.4/rc\">
  <resistance><strength>10</strength><screen_edge_strength>20</screen_edge_strength></resistance>
  <focus><focusNew>yes</focusNew><followMouse>no</followMouse></focus>
  <placement><policy>Smart</policy><center>yes</center></placement>
  <desktops><number>1</number></desktops>
  <keyboard/>
  <mouse/>
  <applications>
    <application class=\"*\">
      <decor>no</decor>
      <maximized>yes</maximized>
    </application>
  </applications>
</openbox_config>
EOF
chown dashboard:dashboard /home/dashboard/.config/openbox/rc.xml"
```

## Step 7: Configure Nginx

```bash
ssh root@DEVICE_IP "cat > /etc/nginx/sites-available/dashboards << 'EOF'
server {
    listen 80 default_server;
    # deploy.sh replaces this site with the deployment's own (config/nginx/dashboards)
    root /var/www/dashboards/app;
    index index.html;
    server_name _;
    
    # Proxy API calls to Python dashboard server
    location /api/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_connect_timeout 30s;
        proxy_read_timeout 120s;
    }
    
    # Legacy JSON endpoints
    location ~ ^/.*\\.json\$ {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host \$host;
    }
    
    # Static files
    location / {
        try_files \$uri \$uri/ =404;
    }
}
EOF

# Enable the site
ln -sf /etc/nginx/sites-available/dashboards /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx"
```

## Step 8: Create Dashboard Server Service

Nothing to do: the first `deploy.sh` installs and enables the server's unit,
`config/common/systemd/dashboard-server.service`, on a host that has none. To have it there before:

```bash
scp config/common/systemd/dashboard-server.service root@DEVICE_IP:/etc/systemd/system/
ssh root@DEVICE_IP "systemctl daemon-reload && systemctl enable dashboard-server"
```

Do not leave out its `PYTHONPATH` line in a unit of your own: `deploy.sh` puts the server's modules
in `/usr/local/lib/python3`, and without the line the server cannot start.

## Step 9: Create Screen Blanking Prevention Service

```bash
ssh root@DEVICE_IP "cat > /etc/systemd/system/disable-blanking.service << 'EOF'
[Unit]
Description=Disable screen blanking
After=graphical.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'sleep 30 && su - dashboard -c \"DISPLAY=:0 xset s off s noblank -dpms\" || true'

[Install]
WantedBy=multi-user.target
EOF"
```

## Step 10: Disable Sleep/Hibernate

```bash
ssh root@DEVICE_IP "
    systemctl mask sleep.target
    systemctl mask suspend.target
    systemctl mask hibernate.target
    systemctl mask hybrid-sleep.target
    
    # Disable console blanking
    echo 0 > /sys/module/kernel/parameters/consoleblank 2>/dev/null || true
"
```

## Step 11: Enable Services

```bash
ssh root@DEVICE_IP "
    systemctl daemon-reload
    systemctl enable nginx
    systemctl enable disable-blanking
"
```

## Step 12: Create Empty Index Page

Create a placeholder page so the kiosk has something to display:

```bash
ssh root@DEVICE_IP "cat > /var/www/dashboards/index.html << 'EOF'
<!DOCTYPE html>
<html>
<head>
    <title>Dashboard</title>
    <style>
        body {
            background: #1a1a2e;
            color: #fff;
            font-family: sans-serif;
            display: flex;
            align-items: center;
            justify-content: center;
            height: 100vh;
            margin: 0;
        }
    </style>
</head>
<body>
    <h1>Dashboard Ready</h1>
</body>
</html>
EOF"
```

## Step 13: Start the Display

```bash
ssh root@DEVICE_IP "systemctl restart getty@tty1"
```

## Verification

### Check Services

```bash
ssh root@DEVICE_IP "
    echo 'nginx:' \$(systemctl is-active nginx)
    echo 'getty@tty1:' \$(systemctl is-active getty@tty1)
"
```

### Check X is Running

```bash
ssh root@DEVICE_IP "pgrep -a Xorg"
```

### Check Chromium is Running

```bash
ssh root@DEVICE_IP "pgrep -a chromium"
```

### Check DPMS is Disabled

```bash
ssh root@DEVICE_IP "su - dashboard -c 'DISPLAY=:0 xset q' | grep -A2 DPMS"
```

Expected output:
```
DPMS (Display Power Management Signaling):
  DPMS is Disabled
```

## Troubleshooting

### Display Not Starting

```bash
# Check getty status
ssh root@DEVICE_IP "systemctl status getty@tty1"

# Check X log
ssh root@DEVICE_IP "cat /home/dashboard/.local/share/xorg/Xorg.0.log | tail -50"

# Restart display chain
ssh root@DEVICE_IP "systemctl restart getty@tty1"
```

### AMD GPU Issues

If using AMD Radeon RX 550, install firmware:

```bash
ssh root@DEVICE_IP "
    apt install -y firmware-amd-graphics
    update-initramfs -u
    reboot
"
```

### Screen Going Blank

```bash
# Manually disable DPMS
ssh root@DEVICE_IP "su - dashboard -c 'DISPLAY=:0 xset s off s noblank -dpms'"

# Check if disable-blanking service ran
ssh root@DEVICE_IP "systemctl status disable-blanking"
```

### Refresh Browser Remotely

```bash
ssh root@DEVICE_IP "su - dashboard -c 'DISPLAY=:0 xdotool key F5'"
```

### Take Screenshot from Kiosk

Capture a screenshot of what's currently displayed on the kiosk screen:

```bash
# Take screenshot and save locally
ssh root@DEVICE_IP "su - dashboard -c 'DISPLAY=:0 scrot /tmp/kiosk-screenshot.png'"

# Download the screenshot
scp root@DEVICE_IP:/tmp/kiosk-screenshot.png ./kiosk-screenshot.png
```

One-liner to capture and download:

```bash
ssh root@DEVICE_IP "su - dashboard -c 'DISPLAY=:0 scrot /tmp/screen.png'" && scp root@DEVICE_IP:/tmp/screen.png ./screen-$(date +%Y%m%d-%H%M%S).png
```

**Note:** The screenshot is captured as the `dashboard` user since that's the user running the X session.

## Hardware Notes

### Dell Wyse 5070 Variants

- **Standard**: Celeron J4105, 4GB RAM, 16GB eMMC
- **Extended**: Pentium Silver J5005, 8GB RAM, 64GB eMMC
- Both support optional AMD GPU via PCIe slot

### Display Connections

- Native DisplayPort (best quality)
- VGA (some models)
- Use adapters for HDMI if needed

### BIOS Settings

Access BIOS with F2 during boot:
- Disable Secure Boot (for Linux)
- Enable Wake-on-LAN (if needed)
- Set boot order to internal storage first
